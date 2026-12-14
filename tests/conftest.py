"""Compatibility shim for genlayer-test 0.30.2 Direct Mode on this VM.

Root cause (found 2026-12-11 while running the suite): genlayer-test
0.30.2's ``gltest.direct.sdk_compat`` imports the SDK as
``from genlayer import calldata`` / ``from genlayer import types``.
The GenVM v0.6.0-rc19 SDK bundle that ``setup_sdk_paths`` resolves
keeps those modules under ``genlayer.py.calldata`` /
``genlayer.py.types`` instead, so both imports raise ImportError.
``_inject_message_to_fd0`` swallows that ImportError and returns
without replacing stdin, and ``genlayer/_internal/msg.py`` then blocks
forever on ``readall()`` of the real stdin. Symptom: every Direct Mode
test hangs at deploy time.

This shim rebinds the five importer helpers to the ``genlayer.py.*``
locations. It only changes how the *test harness* locates SDK modules;
the contract code itself and the GenVM execution are untouched.
If a future genlayer-test release fixes the layout, this file can be
deleted.
"""

import gltest.direct.loader as _loader
import gltest.direct.sdk_compat as _compat
import gltest.direct.vm as _vm
import gltest.direct.wasi_mock as _wasi_mock


def _import_calldata():
    from genlayer.py import calldata

    return calldata


def _import_types():
    from genlayer.py import types

    return types


def _import_address():
    return _import_types().Address


def _import_address_u256():
    types = _import_types()
    return types.Address, types.u256


def _import_lazy():
    return _import_types().Lazy


for _mod in (_compat, _loader, _vm, _wasi_mock):
    if hasattr(_mod, "import_calldata"):
        _mod.import_calldata = _import_calldata
    if hasattr(_mod, "import_types"):
        _mod.import_types = _import_types
    if hasattr(_mod, "import_address"):
        _mod.import_address = _import_address
    if hasattr(_mod, "import_address_u256"):
        _mod.import_address_u256 = _import_address_u256
    if hasattr(_mod, "import_lazy"):
        _mod.import_lazy = _import_lazy


def _allocate_contract_v06(contract_cls, vm, *args, **kwargs):
    """v0.6-compatible replacement for ``gltest.direct.loader._allocate_contract``.

    The stock implementation imports ``_BuilderCtx`` from
    ``genlayer.storage._internal.generate`` and calls
    ``_storage_build(_BuilderCtx.empty(), contract_cls)``. In the v0.6
    SDK bundle that class does not exist and ``_storage_build`` takes
    ``(type, generics_map)`` instead, so the import raises ImportError
    and the loader falls back to plain ``contract_cls(...)`` — an
    instance without ``__type_desc__``, which makes any ``__init__``
    that writes a storage field (e.g. ``self.report_counter = u256(0)``)
    fail with ``AttributeError: ... has no attribute '__type_desc__'``.

    This replacement mirrors the loader's intended first path, but
    with the v0.6 API (same logic as ``genlayer.py.storage.inmem_allocate``,
    except the instance is backed by the test VM's storage manager,
    exactly like the stock loader intended).
    """
    from genlayer.py.storage import ROOT_SLOT_ID
    from genlayer.py.storage._internal.generate import (
        ORIGINAL_INIT_ATTR,
        _storage_build,
    )

    td = _storage_build(contract_cls, {})
    slot = vm._storage.get_store_slot(ROOT_SLOT_ID)
    instance = td.get(slot, 0)

    init = getattr(td, "cls", None)
    if init is None:
        init = getattr(contract_cls, "__init__", None)
    else:
        init = getattr(init, "__init__", None)
    if init is not None:
        if hasattr(init, ORIGINAL_INIT_ATTR):
            init = getattr(init, ORIGINAL_INIT_ATTR)
        init(instance, *args, **kwargs)

    return instance


_loader._allocate_contract = _allocate_contract_v06


def _patch_run_nondet_for_direct_mode_fixed():
    """Fixed ``gltest.direct.loader._patch_run_nondet_for_direct_mode``.

    The stock patch does ``import genlayer.vm as gl_vm`` and silently
    returns on ImportError. In the v0.6 SDK bundle there is no top-level
    ``genlayer/vm.py`` — the module lives at ``genlayer.gl.vm`` — so
    the patch never applies, and ``run_nondet`` / ``run_nondet_unsafe``
    keep the real (cloudpickle + WASM-boundary) implementation. That
    has two consequences in Direct Mode:

    * the leader runs but the validator is never captured, so
      ``direct_vm.run_validator()`` always raises "No validator
      captured";
    * ``run_validator()`` itself does ``import genlayer.vm`` to build
      ``gl_vm.Return(...)``, which also fails.

    This wrapper aliases ``sys.modules['genlayer.vm']`` to the real
    ``genlayer.gl.vm`` module before calling the stock patch, then
    additionally points ``run_nondet_unsafe`` at the same direct-mode
    implementation the stock patch installs for ``run_nondet``
    (both are ``@_lazy_api`` functions with the same
    ``(leader_fn, validator_fn)`` shape, so the direct implementation
    is valid for both).
    """
    import sys

    try:
        import genlayer.gl.vm as gl_vm_real

        sys.modules.setdefault("genlayer.vm", gl_vm_real)
    except ImportError:
        pass

    _orig_patch_run_nondet()

    try:
        import genlayer.gl.vm as gl_vm

        if not getattr(gl_vm, "_direct_run_nondet_unsafe_patched", False):
            gl_vm.run_nondet_unsafe = gl_vm.run_nondet
            gl_vm._direct_run_nondet_unsafe_patched = True
    except ImportError:
        pass


_orig_patch_run_nondet = _loader._patch_run_nondet_for_direct_mode
_loader._patch_run_nondet_for_direct_mode = (
    _patch_run_nondet_for_direct_mode_fixed
)
