"""Discover and install the optional CUDA Flatpak release bundle."""

import configparser
import ctypes
from dataclasses import dataclass
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flatpak_runtime import CUDA_EXTENSION, FLATPAK_ID, has_nvidia_device


ROOT = Path(__file__).resolve().parent.parent
RELEASE_TAG = ROOT / "release-tag"
FLATPAK_INFO = Path("/.flatpak-info")
API = "https://api.github.com/repos/tobias-klein/photo_noise_cleaner/releases/tags/"
EXTENSION_REF = f"runtime/{FLATPAK_ID}.Cuda/x86_64/1"
TIMEOUT = 30
TAG_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int


@dataclass(frozen=True)
class Release:
    tag: str
    bundle_name: str
    parts: tuple[Asset, ...]
    checksums: Asset


@dataclass(frozen=True)
class Installation:
    option: str
    commit: str
    arch: str
    branch: str


def read_release_tag(marker):
    if not marker.is_file():
        return None
    tag = marker.read_text(encoding="utf-8").strip()
    if not TAG_PATTERN.fullmatch(tag):
        raise ValueError("Invalid embedded release version.")
    return tag


def release_tag():
    if os.environ.get("FLATPAK_ID") != FLATPAK_ID:
        return None
    return read_release_tag(RELEASE_TAG)


def extension_missing():
    if (CUDA_EXTENSION / "abi-1").is_file():
        if not all((CUDA_EXTENSION / "python" / package / "__init__.py").is_file()
                   for package in ("torch", "torchvision")):
            raise RuntimeError("The installed NVIDIA extension is incomplete; reinstall it.")
        return False
    if (CUDA_EXTENSION / "python").exists():
        raise RuntimeError("The installed NVIDIA extension is incompatible with this version.")
    return True


def eligible():
    tag = release_tag()
    if not tag or not extension_missing() or not has_nvidia_device():
        return None
    info = read_flatpak_info()
    if info["Instance"]["arch"] != "x86_64":
        return None
    return tag


def read_flatpak_info():
    config = configparser.ConfigParser(interpolation=None)
    if not config.read(FLATPAK_INFO):
        raise RuntimeError("Cannot determine the running Flatpak installation.")
    return config


def _key_file_list(value):
    entries, current = [], []
    escaped = False
    escapes = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\", ";": ";"}
    for char in value:
        if escaped:
            if char not in escapes:
                raise RuntimeError("Invalid Flatpak permission metadata.")
            current.append(escapes[char])
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ";":
            if current:
                entries.append("".join(current))
                current = []
        else:
            current.append(char)
    if escaped:
        raise RuntimeError("Invalid Flatpak permission metadata.")
    if current:
        entries.append("".join(current))
    return entries


def worker_permissions():
    context = read_flatpak_info()["Context"]
    options = []
    for key, allow, deny in (
        ("filesystems", "--filesystem=", "--nofilesystem="),
        ("devices", "--device=", "--nodevice="),
    ):
        for value in _key_file_list(context.get(key, "")):
            options.append((deny + value[1:]) if value.startswith("!") else (allow + value))
    return options


def _allowed_url(url):
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in {"api.github.com", "github.com", "objects.githubusercontent.com",
                                "release-assets.githubusercontent.com"}
        and parsed.username is None and parsed.password is None
        and parsed.port in (None, 443)
    )


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_url(newurl):
            raise RuntimeError("GitHub redirected the download to an unexpected address.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url):
    if not _allowed_url(url):
        raise RuntimeError("Unexpected download address.")
    request = Request(url, headers={"User-Agent": "PhotoNoiseCleaner", "Accept": "application/vnd.github+json"})
    return build_opener(_SafeRedirect()).open(request, timeout=TIMEOUT)


def _read_limited(url, limit):
    with open_url(url) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise RuntimeError("The release metadata is unexpectedly large.")
    return content


def discover(tag):
    try:
        raw = _read_limited(API + quote(tag, safe=""), 4 * 1024 * 1024)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    data = json.loads(raw)
    if data.get("tag_name") != tag or data.get("draft"):
        return None
    assets = {}
    for item in data.get("assets", []):
        if item.get("state") != "uploaded":
            continue
        name, url, size = item.get("name"), item.get("browser_download_url"), item.get("size")
        if not isinstance(name, str) or not isinstance(url, str) or not isinstance(size, int):
            continue
        if size <= 0 or not _allowed_url(url):
            continue
        if name in assets:
            raise RuntimeError(f"Duplicate release asset: {name}")
        assets[name] = Asset(name, url, size)
    bundle_name = f"PhotoNoiseCleaner-{tag}-CUDA-x86_64.flatpak"
    checksums = assets.get("SHA256SUMS")
    single = assets.get(bundle_name)
    part_pattern = re.compile(re.escape(bundle_name) + r"\.part([0-9]{3})\Z")
    numbered = sorted((int(match.group(1)), asset) for name, asset in assets.items()
                      if (match := part_pattern.fullmatch(name)))
    if not checksums or (single and numbered):
        return None
    expected_hashes = parse_checksums(_read_limited(checksums.url, 1024 * 1024))
    if bundle_name not in expected_hashes:
        return None
    expected_parts = {name for name in expected_hashes if part_pattern.fullmatch(name)}
    if expected_parts != {asset.name for _, asset in numbered}:
        return None
    if single:
        return Release(tag, bundle_name, (single,), checksums)
    if not numbered or [number for number, _ in numbered] != list(range(len(numbered))):
        return None
    return Release(tag, bundle_name, tuple(asset for _, asset in numbered), checksums)


def _host(command, *, timeout=60):
    try:
        return subprocess.run(
            ["flatpak-spawn", "--host", "--watch-bus", "--directory=/", "--env=LC_ALL=C", *command],
            capture_output=True, text=True, timeout=timeout, check=True,
        )
    except subprocess.CalledProcessError as exc:
        details = (exc.stderr or exc.stdout or "").strip()
        raise RuntimeError(f"Flatpak command failed: {details or f'exit {exc.returncode}'}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("The Flatpak command timed out.") from exc


def installation():
    instance = read_flatpak_info()["Instance"]
    app_path = Path(instance["app-path"])
    commit, arch, branch = instance["app-commit"], instance["arch"], instance["branch"]
    if not re.fullmatch(r"[0-9a-f]{64}", commit) or arch != "x86_64" or branch != "stable":
        raise RuntimeError("Unsupported Flatpak application identity.")
    expected = app_path.parent
    result = _host(["flatpak", "list", "--app", "--all", "--columns=application,arch,branch,installation"])
    options = []
    for line in result.stdout.splitlines():
        fields = line.split("\t")
        if len(fields) != 4 or fields[:3] != [FLATPAK_ID, arch, branch]:
            continue
        name = fields[3]
        if name == "user":
            option = "--user"
        elif name == "system":
            option = "--system"
        elif re.fullmatch(r"[A-Za-z0-9_-]+", name):
            option = f"--installation={name}"
        else:
            continue
        location = _host(["flatpak", "info", option, "--show-location", "--arch=" + arch, FLATPAK_ID, branch])
        if Path(location.stdout.strip()) == expected:
            options.append(option)
    if len(options) != 1:
        raise RuntimeError("Cannot uniquely identify the running Flatpak installation.")
    return Installation(options[0], commit, arch, branch)


def parse_checksums(content):
    entries = {}
    for line in content.decode("utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *]([^\r\n/\\]+)", line)
        if not match:
            raise RuntimeError("Invalid release checksum file.")
        digest, name = match.groups()
        if name in entries:
            raise RuntimeError(f"Duplicate checksum: {name}")
        entries[name] = digest.lower()
    return entries


def _check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled()


def validate_bundle_ref(bundle):
    """Read the ref from the OSTree static-delta metadata before installing."""
    glib = ctypes.CDLL("libglib-2.0.so.0")
    pointer = ctypes.c_void_p
    declarations = {
        "g_mapped_file_new": (pointer, [ctypes.c_char_p, ctypes.c_int, pointer]),
        "g_mapped_file_get_bytes": (pointer, [pointer]),
        "g_mapped_file_unref": (None, [pointer]),
        "g_bytes_unref": (None, [pointer]),
        "g_variant_type_new": (pointer, [ctypes.c_char_p]),
        "g_variant_type_free": (None, [pointer]),
        "g_variant_new_from_bytes": (pointer, [pointer, pointer, ctypes.c_int]),
        "g_variant_ref_sink": (pointer, [pointer]),
        "g_variant_is_normal_form": (ctypes.c_int, [pointer]),
        "g_variant_get_child_value": (pointer, [pointer, ctypes.c_size_t]),
        "g_variant_lookup_value": (pointer, [pointer, ctypes.c_char_p, pointer]),
        "g_variant_get_string": (ctypes.c_char_p, [pointer, pointer]),
        "g_variant_unref": (None, [pointer]),
    }
    for name, (result, arguments) in declarations.items():
        function = getattr(glib, name)
        function.restype = result
        function.argtypes = arguments
    mapped = glib.g_mapped_file_new(os.fsencode(bundle), False, None)
    if not mapped:
        raise RuntimeError("Cannot read the downloaded Flatpak bundle.")
    data = glib.g_mapped_file_get_bytes(mapped)
    schema = glib.g_variant_type_new(b"(a{sv}tayay(a{sv}aya(say)sstayay)aya(uayttay)a(yaytt))")
    string_type = glib.g_variant_type_new(b"s")
    variant = glib.g_variant_ref_sink(glib.g_variant_new_from_bytes(schema, data, False))
    metadata = ref = None
    try:
        if not glib.g_variant_is_normal_form(variant):
            raise RuntimeError("Invalid Flatpak bundle metadata.")
        metadata = glib.g_variant_get_child_value(variant, 0)
        ref = glib.g_variant_lookup_value(metadata, b"ref", string_type)
        if not ref or glib.g_variant_get_string(ref, None).decode("utf-8") != EXTENSION_REF:
            raise RuntimeError("The downloaded bundle is not the expected NVIDIA extension.")
    finally:
        if ref:
            glib.g_variant_unref(ref)
        if metadata:
            glib.g_variant_unref(metadata)
        glib.g_variant_unref(variant)
        glib.g_variant_type_free(string_type)
        glib.g_variant_type_free(schema)
        glib.g_bytes_unref(data)
        glib.g_mapped_file_unref(mapped)


def download(release, directory, cancel, progress):
    checksum_data = _read_limited(release.checksums.url, 1024 * 1024)
    checksums = parse_checksums(checksum_data)
    required = {release.bundle_name, *(part.name for part in release.parts)}
    if not required.issubset(checksums):
        raise RuntimeError("The release is missing required checksums.")
    destination = Path(directory) / release.bundle_name
    total = sum(part.size for part in release.parts)
    done = 0
    bundle_hash = hashlib.sha256()
    with destination.open("wb") as target:
        for part in release.parts:
            _check_cancel(cancel)
            part_hash = hashlib.sha256()
            count = 0
            with open_url(part.url) as response:
                while True:
                    _check_cancel(cancel)
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > part.size:
                        raise RuntimeError(f"Download is larger than expected: {part.name}")
                    target.write(chunk)
                    bundle_hash.update(chunk)
                    part_hash.update(chunk)
                    done += len(chunk)
                    progress(done, total)
            if count != part.size or part_hash.hexdigest() != checksums[part.name]:
                raise RuntimeError(f"Download verification failed: {part.name}")
    if bundle_hash.hexdigest() != checksums[release.bundle_name]:
        raise RuntimeError("The reconstructed CUDA bundle failed verification.")
    return destination


def run_install(bundle, target, cancel):
    command = [
        "flatpak-spawn", "--host", "--watch-bus", "--directory=/", "--env=LC_ALL=C",
        "--env=FLATPAK_FANCY_OUTPUT=0", "flatpak", "install", target.option, "--no-deps",
        "--no-related", "--bundle", str(bundle),
    ]
    _run_interactive_install(command, cancel)


def _run_interactive_install(command, cancel):
    import pty

    _check_cancel(cancel)
    master, slave = pty.openpty()
    process = None
    try:
        process = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        slave = None
        output = bytearray()
        confirmed = False
        eof = False
        while not eof:
            if cancel.is_set():
                raise Cancelled()
            readable, _, _ = select.select([master], [], [], 0.25)
            if not readable:
                continue
            try:
                chunk = os.read(master, 65536)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            if not chunk:
                eof = True
                continue
            output.extend(chunk)
            if len(output) > 262144:
                del output[:-262144]
            if not confirmed and re.search(
                rb"Proceed with these changes to the [^\r\n?]+\? \[Y/n\]:\s*$", output
            ):
                os.write(master, b"y\n")
                confirmed = True
            elif re.search(rb"\[(?:[Yy]/[Nn]|[0-9]+-[0-9]+)\]:\s*$", output):
                raise RuntimeError("Flatpak requested an unexpected confirmation.")
            if re.search(rb"(?i)(?:password|passphrase)(?: for [^\r\n:]*)?:\s*$", output):
                raise RuntimeError("A graphical authorization agent is required for system installation.")
        while process.poll() is None:
            _check_cancel(cancel)
            try:
                process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                continue
        if process.returncode:
            raise RuntimeError("Flatpak installation failed:\n" + output.decode(errors="replace").strip())
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def install(release, cancel, progress, status):
    target = installation()
    cache = Path(os.environ["XDG_CACHE_HOME"])
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cuda-download-", dir=cache) as directory:
        status("Downloading the NVIDIA extension...")
        bundle = download(release, directory, cancel, progress)
        _check_cancel(cancel)
        status("Verifying the NVIDIA extension...")
        validate_bundle_ref(bundle)
        _check_cancel(cancel)
        status("Installing the NVIDIA extension...")
        run_install(bundle, target, cancel)
        result = _host(["flatpak", "info", target.option, "--show-ref", FLATPAK_ID + ".Cuda", "1"])
        if result.stdout.strip() != EXTENSION_REF:
            raise RuntimeError("Flatpak did not install the expected NVIDIA extension.")
        _host([
            "flatpak", "run", target.option, f"--arch={target.arch}",
            f"--commit={target.commit}", "--command=sh",
            f"{FLATPAK_ID}/{target.arch}/{target.branch}", "-c",
            "test -f /app/cuda/abi-1 && "
            "test -f /app/cuda/python/torch/__init__.py && "
            "test -f /app/cuda/python/torchvision/__init__.py",
        ])
    return target
