"""Phase 8.2.3: finding the Tesseract program, including under the restricted PATH of macOS GUI apps."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from localmind import ocr

APPLE_SILICON = "/opt/homebrew/bin/tesseract"
INTEL = "/usr/local/bin/tesseract"
WIN = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
WIN_X86 = r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"


@pytest.fixture(autouse=True)
def fresh_cache():
    ocr.find_tesseract.cache_clear()
    yield
    ocr.find_tesseract.cache_clear()


@pytest.fixture
def machine(monkeypatch):
    """Simulate a machine: its platform, what PATH finds, and which executables exist. No real files are touched."""

    def setup(platform: str, *, on_path: str | None = None, installed: tuple[str, ...] = ()) -> list[str]:
        checked: list[str] = []

        def is_exec(p: str) -> bool:
            checked.append(p)
            return p in installed

        monkeypatch.delenv("LOCALMIND_TESSERACT_CMD", raising=False)
        monkeypatch.setattr(ocr.sys, "platform", platform)
        monkeypatch.setattr(ocr.shutil, "which", lambda name: on_path)
        monkeypatch.setattr(ocr, "_is_executable", is_exec)
        return checked

    return setup


# ------------------------------------------------------------------------------------------ macOS GUI PATH

def test_macos_restricted_path_finds_apple_silicon_homebrew(machine):
    machine("darwin", installed=(APPLE_SILICON,))
    assert ocr.find_tesseract() == APPLE_SILICON


def test_macos_restricted_path_finds_intel_homebrew(machine):
    machine("darwin", installed=(INTEL,))
    assert ocr.find_tesseract() == INTEL


def test_macos_prefers_apple_silicon_prefix_when_both_exist(machine):
    # an Apple Silicon Mac migrated from Intel can have both; the native /opt/homebrew build comes first
    machine("darwin", installed=(INTEL, APPLE_SILICON))
    assert ocr.find_tesseract() == APPLE_SILICON


def test_macos_missing_installation(machine):
    checked = machine("darwin")
    assert ocr.find_tesseract() is None
    assert checked == [APPLE_SILICON, INTEL]  # only fixed locations; no search


# ------------------------------------------------------------------------------------------ existing behaviour

@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_path_wins_over_default_locations(machine, platform):
    checked = machine(platform, on_path="/custom/bin/tesseract", installed=(APPLE_SILICON, WIN))
    assert ocr.find_tesseract() == "/custom/bin/tesseract"
    assert checked == []


def test_windows_defaults_unchanged(machine):
    machine("win32", installed=(WIN_X86,))
    assert ocr.find_tesseract() == WIN_X86
    ocr.find_tesseract.cache_clear()
    machine("win32", installed=(WIN, WIN_X86))
    assert ocr.find_tesseract() == WIN


def test_windows_does_not_look_in_homebrew_and_macos_not_in_program_files(machine):
    machine("win32", installed=(APPLE_SILICON,))
    assert ocr.find_tesseract() is None
    ocr.find_tesseract.cache_clear()
    machine("darwin", installed=(WIN,))
    assert ocr.find_tesseract() is None


def test_linux_relies_on_path_only(machine):
    checked = machine("linux", installed=(APPLE_SILICON, INTEL))
    assert ocr.find_tesseract() is None and checked == []


def test_explicit_setting_wins_everywhere(machine, monkeypatch, tmp_path: Path):
    exe = tmp_path / "my tesseract" / ("tesseract.exe" if os.name == "nt" else "tesseract")
    exe.parent.mkdir()
    exe.write_bytes(b"")
    machine("darwin", on_path="/usr/bin/tesseract", installed=(APPLE_SILICON,))
    monkeypatch.setenv("LOCALMIND_TESSERACT_CMD", str(exe))
    assert ocr.find_tesseract() == str(exe)


def test_explicit_setting_to_a_missing_file_falls_back(machine, monkeypatch, tmp_path: Path):
    machine("darwin", installed=(INTEL,))
    monkeypatch.setenv("LOCALMIND_TESSERACT_CMD", str(tmp_path / "nope" / "tesseract"))
    assert ocr.find_tesseract() == INTEL


def test_status_reports_missing_program(machine, monkeypatch):
    pytest.importorskip("pytesseract")
    machine("darwin")
    ok, why = ocr.ocr_status()
    assert not ok and "Tesseract program was not found" in why


# ------------------------------------------------------------------------------------------ real executables

@pytest.mark.skipif(os.name == "nt", reason="POSIX execute permission")
def test_default_location_must_be_executable(tmp_path: Path):
    f = tmp_path / "tesseract"
    f.write_bytes(b"#!/bin/sh\n")
    f.chmod(0o644)
    assert not ocr._is_executable(str(f))
    f.chmod(0o755)
    assert ocr._is_executable(str(f))
    assert not ocr._is_executable(str(tmp_path))  # a folder is not a program


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS GUI-app PATH")
def test_real_macos_gui_path(tmp_path: Path):
    """Start Python the way a GUI app starts the MCP server: PATH without the Homebrew prefixes."""
    installed = [p for p in (APPLE_SILICON, INTEL) if ocr._is_executable(p)]
    if not installed:
        pytest.skip("Tesseract is not installed with Homebrew on this Mac")
    src = str(Path(__file__).resolve().parents[1] / "src")
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONPATH": src, "HOME": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", "from localmind import ocr; print(ocr.find_tesseract())"],
                         capture_output=True, text=True, env=env, timeout=60, check=True).stdout.strip()
    assert out == installed[0]
