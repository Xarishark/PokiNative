"""Syntax-check the runtime sources that build without generated game code.

    python tools/check_compile.py

Every runtime/*.c and runtime/platform/*.c is compiled with clang -fsyntax-only
-Wall, so a change that breaks the Linux build fails here before a release
build finds it (the vendored FSR 3 sources shipped Windows-only and broke the
Linux compile unnoticed until a local build hit it). Files that cannot build
outside the maintainer's machine are skipped, with the reason:

- *_win.c are compiled only on Windows (and *_sdl.c only off it), mirroring
  the skip rules in build_game.py.
- boot.c, frame_rate.c, loader.c, memory.c and romfs.c include layout.h or
  romfs_config.h, and lua_mod.c includes menu_mod.inc; the lift and the build
  write those from game files, which never enter this repository.

Headers come from toolchain/deps-linux/include when the bundled toolchain is
present (a developer machine or an unpacked AppImage); otherwise the SDL 3 and
Vulkan headers the AppImage build uses are fetched into toolchain/deps-check
with the same pinned downloads as make_appimage.py, and the opus, vpx, zstd
and vulkan headers come from the distribution's development packages
(libvulkan-dev libopus-dev libvpx-dev libzstd-dev, also listed in the CI
workflow). Standard library only, so it runs in CI before any environment.
"""

import hashlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / 'runtime'
CACHE = ROOT / 'toolchain' / 'appimage-downloads'
CHECK_DEPS = ROOT / 'toolchain' / 'deps-check'

# The same pinned downloads as make_appimage.py (SDL headers only, no build).
SDL_URL = 'https://github.com/libsdl-org/SDL/releases/download/release-3.4.20/SDL3-3.4.20.tar.gz'
SDL_SHA = 'f3bb06f55bed9557227a700af2ea62e49497ebdf58037732a731a5fb3ef8581f'
VULKAN_URL = 'https://codeload.github.com/KhronosGroup/Vulkan-Headers/tar.gz/refs/tags/v1.4.335'
VULKAN_SHA = '8ee39bee575bdccc1ecacd0bdb26f181841de35d7409a3eca468c6b622daa2f1'
VMA_URL = ('https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator/'
           'v3.4.0/include/vk_mem_alloc.h')
VMA_SHA = '8487b7995ad3b263eb73bc5b9a77d71aa69b6bef5d58a715c02d2663afd81f1a'

WINDOWS = sys.platform in ('win32', 'cygwin', 'msys')

# Files that need headers the lift and the build write on the maintainer's machine.
GENERATED_ONLY = {'boot.c', 'frame_rate.c', 'loader.c', 'memory.c', 'romfs.c', 'lua_mod.c'}


def fetch(url, digest, filename):
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / filename
    if target.is_file():
        with target.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() == digest:
                return target
    temp = target.with_suffix('.download')
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'KarPur-Check/1'}),
                                    timeout=120) as response, temp.open('wb') as f:
            shutil.copyfileobj(response, f)
        with temp.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != digest:
                raise RuntimeError(f'Checksum mismatch for {filename}')
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def include_dirs():
    """The bundled include tree when present, else the pinned headers under toolchain/deps-check."""
    bundled = ROOT / 'toolchain' / 'deps-linux' / 'include'
    if (bundled / 'SDL3' / 'SDL.h').is_file():
        return [bundled, bundled / 'vma'], False
    include = CHECK_DEPS / 'include'
    if not (include / 'SDL3' / 'SDL.h').is_file():
        with tempfile.TemporaryDirectory() as work:
            with tarfile.open(fetch(SDL_URL, SDL_SHA, 'sdl3.tar.gz')) as tar:
                members = [m for m in tar.getmembers() if '/include/' in m.name and m.isfile()]
                tar.extractall(work, members=members, filter='data')
            src = next(Path(work).rglob('include'))   # the tarball's single include tree (SDL3-3.4.20/include)
            shutil.copytree(src, include, dirs_exist_ok=True)
    if not (include / 'vulkan' / 'vulkan.h').is_file():
        with tempfile.TemporaryDirectory() as work:
            with tarfile.open(fetch(VULKAN_URL, VULKAN_SHA, 'vulkan-headers.tar.gz')) as tar:
                members = [m for m in tar.getmembers() if '/include/' in m.name]
                tar.extractall(work, members=members, filter='data')
            src = next(Path(work).glob('Vulkan-Headers-*/include'))
            shutil.copytree(src, include, dirs_exist_ok=True)
    (include / 'vma').mkdir(parents=True, exist_ok=True)
    vma = include / 'vma' / 'vk_mem_alloc.h'
    if not vma.is_file():
        shutil.copyfile(fetch(VMA_URL, VMA_SHA, 'vk_mem_alloc.h'), vma)
    return [include, include / 'vma'], True


def sources():
    for path in sorted(RUNTIME.glob('*.c')) + sorted((RUNTIME / 'platform').glob('*.c')):
        name = path.name
        other = 'linux.c' if WINDOWS else 'win32.c'
        if name.endswith('_sdl.c' if WINDOWS else '_win.c') or name == other:
            continue   # the platform build skips the other OS's files (build_game.py)
        if name in GENERATED_ONLY:
            continue
        yield path


def main():
    if not shutil.which('clang'):
        print('check_compile: clang not found')
        return 1
    dirs, fetched = include_dirs()
    flags = ['clang', '-fsyntax-only', '-Wall', '-fno-strict-aliasing',
             '-I', str(RUNTIME), '-I', str(RUNTIME / 'third_party' / 'imgui')]
    for d in dirs:
        flags += ['-I', str(d)]
    checked, failed = 0, 0
    for path in sources():
        run = subprocess.run([*flags, str(path)], capture_output=True, text=True)
        if run.returncode:
            failed += 1
            first = next((line for line in run.stderr.splitlines() if 'error:' in line), 'unknown error')
            print(f'FAIL {path.relative_to(ROOT)}: {first}')
        checked += 1
    print(f'check_compile: {checked} files checked{", headers fetched into toolchain/deps-check" if fetched else ""}, '
          f'{failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
