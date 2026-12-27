#!/usr/bin/env python3
"""Build the complete Chinese package.

  python tools/build.py --modernizer <source tree> --release <Modernizer release> --game <game> --pack <texture pack>

--modernizer  checkout of haekb/nolf2-modernizer with patches/modernizer.patch applied
--release     MODERNIZER.REZ of the Modernizer release, for the files that are not built here
--game        game folder with the original images
--pack        folder with Upscale.PART1.REZ to PART3.REZ. With it the images for the texture pack are
              made too, and the standard images get better backgrounds
--images      folder to keep the redrawn images in. They are only made again when their recipe,
              fonts or tool are newer
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rez  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = "无人永生2.exe"
PACK = ("Upscale.PART1.REZ", "Upscale.PART2.REZ", "Upscale.PART3.REZ")
LIBRARIES = "Lib_Lith;Lib_StdLith;MFCStub;ButeMgr;CryptMgr;RegMgr;LTGUIMgr"


def visual_studio() -> Path:
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    found = subprocess.run([vswhere, "-products", "*", "-latest", "-requires",
                            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
                           capture_output=True, text=True, check=True).stdout.strip()
    if not found:
        raise RuntimeError("Visual Studio Build Tools with the C++ tools were not found")
    return Path(found)


def run(command: str, folder: Path) -> None:
    result = subprocess.run(f'"{visual_studio()}\\VC\\Auxiliary\\Build\\vcvars32.bat" >nul 2>nul && {command}',
                            cwd=folder, shell=True, env=dict(os.environ, VSLANG="1033"))
    if result.returncode:
        raise RuntimeError(f"command failed: {command}")


def build_game(tree: Path, toolset: str) -> None:
    for targets in (LIBRARIES, "JServerDir", "ClientShellDLL;Object;ClientFxDLL"):
        run(f'msbuild "{tree}\\Game\\TO2-Game.sln" "-t:{targets}" -p:Configuration=Final -p:Platform=x86 '
            f'-p:PlatformToolset={toolset} -p:MultiProcessorCompilation=true -p:UseOfMfc=false -m -nologo -v:q -clp:ErrorsOnly', tree)


def copy_icon(program: Path, icon: Path) -> None:
    """Write the first icon of a program as an .ico file, so the launcher can look like the game."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LoadLibraryExW.restype = kernel.FindResourceW.restype = kernel.LoadResource.restype = ctypes.c_void_p
    kernel.LockResource.restype = ctypes.c_void_p
    kernel.FindResourceW.argtypes = [ctypes.c_void_p] * 3
    kernel.LoadResource.argtypes = kernel.SizeofResource.argtypes = [ctypes.c_void_p] * 2
    kernel.LockResource.argtypes = kernel.FreeLibrary.argtypes = [ctypes.c_void_p]
    kernel.EnumResourceNamesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    module = kernel.LoadLibraryExW(str(program), None, 2)  # as data
    if not module:
        raise RuntimeError(f"cannot open {program}")

    def read(kind: int, name: int) -> bytes:
        found = kernel.FindResourceW(module, name, kind)
        if not found:
            raise RuntimeError(f"{program} has no icon")
        return ctypes.string_at(kernel.LockResource(kernel.LoadResource(module, found)), kernel.SizeofResource(module, found))

    try:
        groups = []
        callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            lambda _module, _kind, name, _param: groups.append(name) or 1)
        kernel.EnumResourceNamesW(module, 14, callback, None)
        group = read(14, min(groups)) if groups else b""
        if len(group) < 6:
            raise RuntimeError(f"{program} has no icon")
        count = struct.unpack_from("<H", group, 4)[0]
        entries = [struct.unpack_from("<12sH", group, 6 + 14 * index) for index in range(count)]
        pictures = [read(3, number) for _, number in entries]
    finally:
        kernel.FreeLibrary(module)
    offset, head = 6 + 16 * count, bytearray(group[:6])
    for (entry, _), picture in zip(entries, pictures):
        head += entry + struct.pack("<I", offset)
        offset += len(picture)
    icon.write_bytes(bytes(head) + b"".join(pictures))


def set_text_resources(program: Path, texts: dict[str, Path]) -> None:
    """Replace the credits, which are stored as TEXT resources."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.BeginUpdateResourceW.restype = ctypes.c_void_p
    kernel.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ushort, ctypes.c_char_p, ctypes.c_uint]
    kernel.EndUpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    update = kernel.BeginUpdateResourceW(str(program), False)
    if not update:
        raise RuntimeError(f"cannot change {program}")
    for name, path in texts.items():
        data = path.read_bytes().removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") + b"\0"
        if not kernel.UpdateResourceW(update, "TEXT", name, 1033, data, len(data)):
            raise RuntimeError(f"cannot write {name}")
    if not kernel.EndUpdateResourceW(update, False):
        raise RuntimeError(f"cannot change {program}")


def copy_program(source: Path, target: Path, tree: Path) -> None:
    """Copy a compiled file without the location of the source folder, which the compiler writes into it."""
    folder = str(tree).encode("mbcs")
    data = re.sub(re.escape(folder), lambda found: b"." * len(found[0]), source.read_bytes(), flags=re.IGNORECASE)
    target.write_bytes(data)


def make_images(game: Path, pack: Path | None, folder: Path, model: Path) -> list[Path]:
    """Redraw the images with text; returns the standard set and, with the texture pack, its own set."""
    source = [ROOT / "tools/images.py", ROOT / "translations/images.txt", *(ROOT / "assets/image-fonts").glob("*.ttf")]
    newest = max(path.stat().st_mtime for path in source)
    options = ["--pack", pack] if pack else []
    sets = {}
    # The set for the texture pack comes first, the standard set uses its repaired backgrounds again
    for name in (("hd", "standard") if pack else ("standard",)):
        output, done = folder / name, folder / f"{name}.done"
        if not done.exists() or done.stat().st_mtime < newest:
            shutil.rmtree(output, ignore_errors=True)
            subprocess.run([sys.executable, ROOT / "tools/images.py", "--game", game, "--output", output, "--model", model,
                            *options, *(["--hd"] if name == "hd" else [])], check=True)
            done.touch()
        sets[name] = output
    if not pack:
        print("no texture pack: NOLF2_CN_HD.REZ is not built")
    return [sets[name] for name in ("standard", "hd") if name in sets]


def runtime_libraries() -> list[Path]:
    """The Visual C++ runtime, so that players do not have to install it."""
    folders = sorted((visual_studio() / "VC/Redist/MSVC").glob("*/x86/Microsoft.VC*.CRT"))
    if not folders:
        raise RuntimeError("the Visual C++ redistributable files were not found")
    return [folders[-1] / name for name in ("msvcp140.dll", "vcruntime140.dll")]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--modernizer", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--pack", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--images", type=Path, default=ROOT / "build/images")
    parser.add_argument("--model", type=Path, default=ROOT / "build/models/lama_fp32.onnx", help="LaMa model used to repair the images")
    parser.add_argument("--install", action="store_true", help="copy the package to the game folder")
    parser.add_argument("--toolset", default="v143")
    parser.add_argument("--skip-client", action="store_true", help="use the game DLLs that are already built")
    args = parser.parse_args()
    tree, output, game = args.modernizer.resolve(), args.output.resolve(), args.game.resolve()
    pack = args.pack.resolve() if args.pack else None
    package = output / "NOLF2_CN"
    optional = output.with_name(output.name + "-hd") / "Custom/Mods/Modernizer"

    if not (game / "GAME2.REZ").exists():
        raise RuntimeError(f"{game} is not a NOLF 2 folder")
    if pack and not all((pack / name).is_file() for name in PACK):
        raise RuntimeError(f"the texture pack in {pack} is not complete")
    package.mkdir(parents=True, exist_ok=True)
    images = make_images(game, pack, args.images.resolve(), args.model.resolve())
    if not args.skip_client:
        build_game(tree, args.toolset)

    built = tree / "Game/built/Final"
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        content = work / "rez"
        shutil.copytree(tree / "Assets/Mod", content)
        for name in ("CRES.DLL", "SRES.DLL"):
            if rez.extract(args.release.resolve(), name, work) != 1:
                raise RuntimeError(f"{name} not found in {args.release}")
        shutil.copyfile(work / "SRES.DLL", content / "SRES.DLL")
        subprocess.run([sys.executable, ROOT / "tools/cres_strings.py", "import", work / "CRES.DLL",
                        ROOT / "translations/NOLF2_en_zh.tsv", content / "CRES.DLL"], check=True)
        set_text_resources(content / "CRES.DLL", {"CREDITS": ROOT / "translations/credits.txt", "INTRO": ROOT / "translations/intro.txt"})
        for font in (ROOT / "assets/fonts").glob("*.TTF"):
            shutil.copyfile(font, content / "Interface/Fonts" / font.name)
        shutil.copyfile(ROOT / "translations/JUKEBOX.TXT", content / "Attributes/Jukebox.txt")
        copy_program(built / "ClientShellDLL/TO2/CShell.dll", content / "CSHELL.DLL", tree)
        copy_program(built / "ObjectDll/TO2/Object.lto", content / "OBJECT.LTO", tree)
        copy_program(built / "ClientFxDll/ClientFx.fxd", content / "CLIENTFX.FXD", tree)
        shutil.copytree(images[0], content, dirs_exist_ok=True)
        rez.create(content, package / "NOLF2_CN.REZ")
        if len(images) > 1:
            optional.mkdir(parents=True, exist_ok=True)
            rez.create(images[1], optional / "NOLF2_CN_HD.REZ")

        copy_icon(game / "NOLF2.exe", work / "game.ico")
        run(f'rc /nologo /i "{work}" /fo "{work}\\launcher.res" launcher.rc && '
            f'cl /nologo /utf-8 /std:c++17 /W4 /EHsc /O2 /MT /DUNICODE /Fo"{work}\\\\" /Fe"{output}\\{LAUNCHER}" '
            f'launcher.cpp "{work}\\launcher.res" /link /SUBSYSTEM:WINDOWS', ROOT / "src")

    copy_program(tree / "Game/Release/JServerDir.dll", package / "JServerDir.dll", tree)
    shutil.copyfile(tree / "libs/SDL2-2.0.12/lib/x86/SDL2.dll", package / "SDL2.dll")
    for path in runtime_libraries():
        shutil.copyfile(path, package / path.name)
    shutil.copyfile(tree / "Assets/JServerInfo.txt", output / "JServerInfo.txt")
    shutil.copyfile(ROOT / "assets/Default.prf", package / "Default.prf")
    shutil.copyfile(ROOT / "docs/安装说明.txt", output / "无人永生2中文版说明.txt")
    shutil.copytree(ROOT / "licenses", package / "licenses", dirs_exist_ok=True)

    if args.install:
        shutil.copytree(output, game, dirs_exist_ok=True)
        if len(images) > 1 and all((game / "Custom/Mods/Modernizer" / name).is_file() for name in PACK):
            shutil.copyfile(optional / "NOLF2_CN_HD.REZ", game / "Custom/Mods/Modernizer/NOLF2_CN_HD.REZ")
        # The launcher makes a new copy of the engine on the next start
        (game / "NOLF2_CN/Lithtech.exe").unlink(missing_ok=True)
        print(f"installed to {game}")
    print(f"package: {output}")
    if len(images) > 1:
        print(f"optional images for the texture pack: {optional}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
