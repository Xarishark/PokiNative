"""Check the free shared-font fallback without game files or firmware.

Compiles runtime/font_fallback.c on its own with a small C harness (clang, or the compiler in $CC) and checks, for each of
the six shared font types, that the bundled free font of runtime/fonts loads in the layout nn::pl hands out (the 8-byte
header with the fixed key, then the unchanged font), that a missing folder, a file that is not a font and a cut font are
refused, and that tools/build_game.py copies runtime/fonts into fallback-fonts next to the exe.

  python tests/test_font_fallback.py
"""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
FONTS = ROOT / 'runtime' / 'fonts'
KEY = 0x49621806
WANT = ['NotoSans-Regular.ttf', 'NotoSansSC-Regular.otf', 'NotoSansSC-Regular.otf', 'NotoSansTC-Regular.otf',
        'NotoSansKR-Regular.otf', 'NotoSans-Regular.ttf']

# Loads type argv[2] from folder argv[1] and writes what it got (header and font) to argv[3]; prints the size.
HARNESS = r'''
#include <stdio.h>
#include <stdlib.h>
#include "font_fallback.h"
static void *alloc(uint64_t n) { return malloc(n); }
int main(int argc, char **argv) {
    if (argc != 4) return 2;
    uint8_t *p = (uint8_t *)1;
    char path[1024];
    uint64_t size = ov_fallback_font_load(argv[1], atoi(argv[2]), alloc, &p, path, sizeof path);
    if (!size) { printf("0 %s\n", p ? "set" : "null"); return 0; }
    FILE *f = fopen(argv[3], "wb");
    fwrite(p, 1, size + 8, f);
    fclose(f);
    printf("%llu %s\n", (unsigned long long)size, path);
    return 0;
}
'''


def compiler():
    for cc in [os.environ.get('CC'), 'clang', 'cc', 'gcc']:
        if cc and shutil.which(cc):
            return cc
    sys.exit('test_font_fallback: no C compiler (clang, cc or gcc) found')


def main():
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        (tmp / 'harness.c').write_text(HARNESS, encoding='utf-8')
        exe = tmp / ('harness.exe' if os.name == 'nt' else 'harness')
        subprocess.run([compiler(), '-std=c11', '-O1', '-Wall', '-Werror', '-I', str(ROOT / 'runtime'),
                        str(tmp / 'harness.c'), str(ROOT / 'runtime' / 'font_fallback.c'), '-o', str(exe)], check=True)

        def load(folder, font_type):
            out = tmp / 'out.bin'
            out.unlink(missing_ok=True)
            r = subprocess.run([str(exe), str(folder), str(font_type), str(out)], capture_output=True, text=True,
                               check=True)
            size = int(r.stdout.split()[0])
            if not size:
                assert r.stdout.split()[1] == 'null', 'a refused font left the output pointer set'
                return 0, b''
            return size, out.read_bytes()

        for font_type, name in enumerate(WANT):
            font = (FONTS / name).read_bytes()
            size, got = load(FONTS, font_type)
            assert size == len(font), f'type {font_type}: size {size}, file {len(font)}'
            magic, = struct.unpack('<I', got[:4])
            coded, = struct.unpack('>I', got[4:8])
            assert magic ^ KEY == 0x18029a7f, f'type {font_type}: header magic {magic:#x}'
            assert coded ^ KEY == len(font), f'type {font_type}: header size'
            assert got[8:] == font, f'type {font_type}: the font bytes changed'
            print(f'font type {font_type}: {name}, {size} bytes, pl header checked')

        assert load(tmp / 'no-such-folder', 0) == (0, b''), 'a missing folder gave a font'
        assert load(FONTS, 6) == (0, b'') and load(FONTS, -1) == (0, b''), 'an invalid type gave a font'
        bad = tmp / 'bad'
        bad.mkdir()
        (bad / WANT[0]).write_bytes(b'not a font at all, just text' * 10)
        assert load(bad, 0) == (0, b''), 'a file that is not a font was accepted'
        (bad / WANT[0]).write_bytes((FONTS / WANT[0]).read_bytes()[:4096])
        assert load(bad, 0) == (0, b''), 'a cut font was accepted'
        print('refused: missing folder, invalid type, a file that is not a font, a cut font')

        import build_game
        game = tmp / 'game'
        game.mkdir()
        (game / 'fallback-fonts').mkdir()
        (game / 'fallback-fonts' / 'old.ttf').write_bytes(b'x')
        with mock.patch.object(build_game, 'RUNTIME', ROOT / 'runtime'):
            build_game.copy_fallback_fonts(game)
            build_game.copy_fallback_fonts(game)   # a second run copies nothing new
        copied = sorted(p.name for p in (game / 'fallback-fonts').iterdir())
        assert copied == sorted(p.name for p in FONTS.iterdir()), copied
        size, _ = load(game / 'fallback-fonts', 4)
        assert size == (FONTS / WANT[4]).stat().st_size
        print(f'build_game.copy_fallback_fonts: {len(copied)} files next to the exe, a stale file removed')
    print('test_font_fallback: OK')


if __name__ == '__main__':
    main()
