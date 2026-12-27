"""Schema checker for the wend repo: the first layer of the PR gate.

  python3 tools/check.py                 check every fix, route, box and run in the repo
  python3 tools/check.py --ids           also print each fix's and route's content id
  python3 tools/check.py --repin         after editing fixes, point every route at their new ids (matched by name)
  python3 tools/check.py --compile FILE  print the shell commands a fix compiles to on its family's adapter
  python3 tools/check.py --also-runs DIR  also hold the runs under DIR (./wend verify's local ones) to the decoy check

Standard library only (Python 3.11+ for tomllib). Exit status 1 on any error. The rules live in SPEC.md; this file
is the executable copy of them, and when the two disagree this file is the bug.
"""
import fnmatch
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
import warnings

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backends  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PKG = r"[A-Za-z0-9][A-Za-z0-9._+-]*"  # rpm names have capitals (NetworkManager) and underscores
ETC_PATH = r"/etc/[A-Za-z0-9_./-]+"
MYSQL_KEY = r"[a-z][a-z0-9-]*"
FAMILY = r"[A-Za-z_+]+"  # a name family: no digits or dots, nothing from the first "-" on (SPEC "restores and adds")
MYSQL_VALUE = r"[A-Za-z0-9_./:,@+-]*"
ETC_GLOB = r"/etc/[A-Za-z0-9_./*-]+"
CORE_OPS = {"install", "remove", "repair", "force-remove", "write-file", "pm-option"}
# Characters no adapter argument pattern may accept: values land in root shell commands.
UNSAFE = ["%", "'", '"', " ", "\t", "\n", "$", "`", ";", "&", "|", "<", ">", "(", ")", "{", "}", "\\", "*", "?", "[", "~"]
# Whatever an adapter's patterns say, a value a fix passes to an adapter op is held to this too: no shell
# metacharacters, no printf %, and no leading - (it would read as an option).
SAFE_VALUE = r"[A-Za-z0-9_.:/+=@][A-Za-z0-9_.:/+=@-]*"
REPO_URL = r"[A-Za-z0-9.-]+(/[A-Za-z0-9._-]+)+"
APT_URL = r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._-]+)*"
ADAPTER_KEYS = {"schema", "family", "backend", "release_file", "ladder", "may_skip", "harness_owned", "writable",
                "managed", "force", "releases", "mirror", "hop", "predicates", "pm_options", "box", "ops", "checks",
                "kv", "hardware", "addons", "runtimes", "relocate", "relocate_grub_legacy", "keys"}
CPU_LEVELS = ("x86-64", "x86-64-v2", "x86-64-v3")  # SPEC "Hardware preflight"
HARDWARE_KEYS = {"cpu", "ram_mib", "disk_mib", "boot_mib", "drivers", "note"}
OLD_KERNELS = ("running", "autoremove")
RUNTIMES = ("python2",)  # SPEC "Runtime preflight"


def family(pkg):
    """A package's name family (SPEC "restores and adds"): digits and dots removed, nothing from the first "-" on."""
    return re.sub(r"[0-9.]", "", pkg).split("-")[0]


def installed_families(doc):
    """The families of the packages a fix's own steps install (install, or a transit's reinstall): what its adds may
    name. The checker and both hop compilers use this, so a direct `wend replay` holds a fix to the same rule."""
    steps = [s for ph in ("pre", "post") for s in (doc.get(ph) or []) if isinstance(s, dict)]
    return {family(p) for s in steps for p in (s.get("packages", []) if s.get("op") == "install" else
                                               s.get("reinstall") or []) if isinstance(p, str)}


def canonical(obj):
    """Canonical JSON: sorted keys, no whitespace, UTF-8. TOML is the authoring format; ids hash this."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def content_id(doc):
    """A fix's or route's id covers what it does, never what it is called: [meta] is left out."""
    return "sha256:" + hashlib.sha256(canonical({k: v for k, v in doc.items() if k != "meta"})).hexdigest()


def load_adapters():
    return {os.path.basename(p)[:-5]: tomllib.loads(Path(p).read_text()) for p in glob.glob(f"{ROOT}/adapters/*.toml")}


def rung(adapter, release):
    """The ladder release a box that starts at `release` stands on: the release itself, or the one it `joins` (SPEC
    "Adapter format"): Scientific Linux 7 is not on the EL ladder, and its boxes take the routes from centos7."""
    rel = (adapter or {}).get("releases", {}).get(release)
    j = rel.get("joins") if isinstance(rel, dict) else None
    return j if isinstance(j, str) else release


# ---------- validation ----------

def check_adapter(a, where):
    """An adapter can narrow what fixes may do, never widen it past what its backend implements (tools/backends.py
    holds the lists). CI also takes adapters from the base branch; this is the second lock."""
    errs = []
    if a.get("schema") != "wend.adapter/0":
        return [f"{where}: schema must be 'wend.adapter/0'"]
    if set(a) - ADAPTER_KEYS:
        errs.append(f"{where}: unknown keys {sorted(set(a) - ADAPTER_KEYS)}")
    for k in ("family", "backend", "release_file", "ladder", "force", "hop", "predicates", "checks"):
        if k not in a:
            errs.append(f"{where}: missing {k}")
    b = backends.BACKENDS.get(a.get("backend"))
    if not b:
        return errs + [f"{where}: backend must be one of {sorted(backends.BACKENDS)}"]
    if not set(a.get("force", [])) <= b.FORCE:
        errs.append(f"{where}: force may only name {sorted(b.FORCE)} on the {b.name} backend")
    if not set(a.get("pm_options", {})) <= b.PM_OPTIONS:
        errs.append(f"{where}: pm_options may only name {sorted(b.PM_OPTIONS)} on the {b.name} backend")
    if not set(a.get("ops", {})) <= b.OPS:
        errs.append(f"{where}: the {b.name} backend has no ops {sorted(set(a.get('ops', {})) - b.OPS)}")
    if not set(a.get("may_skip", [])) <= set(a.get("ladder", [])[1:-1]):
        errs.append(f"{where}: may_skip names releases that aren't inside the ladder")
    if "harness_owned" in a and not (isinstance(a["harness_owned"], list) and
                                     all(isinstance(p, str) for p in a["harness_owned"])):
        errs.append(f"{where}: harness_owned must be a list of paths")
    for op, d in a.get("ops", {}).items():
        if not isinstance(d, dict) or not isinstance(d.get("args"), dict):
            errs.append(f"{where}: ops.{op} needs an args table")
            continue
        for name, spec in d["args"].items():
            for kind in ("pattern", "list", "table"):
                if kind in spec:
                    pat = spec[kind]
                    if not isinstance(pat, str) or any(t in pat for t in ("(?=", "(?!", "(?<=", "(?<!")):
                        errs.append(f"{where}: ops.{op}.args.{name}: {pat!r} is not a portable regex")
                        continue
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", FutureWarning)
                        if any(re.fullmatch(pat, f"a{c}b") or re.fullmatch(pat, c) for c in UNSAFE):
                            errs.append(f"{where}: ops.{op}.args.{name}: {pat!r} accepts shell metacharacters")
            if not any(k in spec for k in ("enum", "pattern", "list", "path", "paths", "table")):
                errs.append(f"{where}: ops.{op}.args.{name} has no spec")
            for k in ("path", "paths"):
                if k in spec and spec[k] not in ("writable", "managed", "kv"):
                    errs.append(f"{where}: ops.{op}.args.{name}: {k} must name writable, managed or kv")
    for p, d in a.get("kv", {}).items():
        if not re.fullmatch(ETC_PATH, p) or not isinstance(d, dict) or not isinstance(d.get("keys"), list) or \
                not d["keys"] or not all(isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_]+", k) for k in d["keys"]):
            errs.append(f"{where}: kv.{p!r} needs a path under /etc and plain keys")
    for r, rel in a.get("releases", {}).items():  # SPEC "Kernels and the bootloader"
        if isinstance(rel, dict) and rel.get("reboot", "before-post") != "before-post":
            errs.append(f"{where}: releases.{r}.reboot can only be \"before-post\"")
        t = rel.get("transit") if isinstance(rel, dict) else None  # SPEC "Hardware preflight": its kernel in /boot
        if t is not None and not (isinstance(t, dict) and type(t.get("boot_mib")) is int and t["boot_mib"] > 0):
            errs.append(f"{where}: releases.{r}.transit.boot_mib must be the MiB its kernel takes in /boot")
        # a release off the ladder that boxes start at, on the rung it joins: never a hop's target, so nothing a hop
        # into it would run
        if isinstance(rel, dict) and "joins" in rel:
            on = a.get("releases", {}).get(rel["joins"]) if isinstance(rel["joins"], str) else None
            if r in a.get("ladder", []) or not isinstance(on, dict) or rel["joins"] not in a.get("ladder", []) or \
                    "joins" in on or rel.get("major") != on.get("major") or \
                    set(rel) & {"upgrade", "bootstrap", "transit", "reboot", "gpgkeys", "drop_keys"}:
                errs.append(f"{where}: releases.{r}.joins must name a ladder release with the same major, from a "
                            "release off the ladder with no upgrade, bootstrap, transit, reboot, gpgkeys or drop_keys")
    if a.get("backend") == "apt":  # SPEC "Adapter format": the mirrors land in root shell commands as {mirror}
        for k in ("archive", "current"):
            u = a.get("releases", {}).get(k)
            if not (isinstance(u, str) and (re.fullmatch(APT_URL, u) or re.fullmatch(REPO_URL, u) and
                                            isinstance(a.get("mirror", {}).get("shim"), str))):
                errs.append(f"{where}: releases.{k} must be an http(s) URL, or host/path through [mirror].shim")
    errs += check_hardware(a, where)
    errs += check_runtimes(a, where)
    if not isinstance(a.get("addons", {}), dict):
        return errs + [f"{where}: addons must be a table"]
    for n, ad in a.get("addons", {}).items():  # SPEC "Add-on repositories": their values land in root shell commands
        rels = a.get("releases", {})
        if a.get("backend") != "rpm" or not re.fullmatch(r"[a-z0-9]+", n) or not isinstance(ad, dict) or \
                not {"vendor", "repos"} <= set(ad) <= {"marker", "vendor", "repos", "gpgkeys", "libs",
                                                       "module_hotfixes"} or \
                "marker" in ad and not (isinstance(ad["marker"], str) and re.fullmatch(PKG, ad["marker"])) or \
                not isinstance(ad.get("module_hotfixes", False), bool) or not isinstance(ad["vendor"], str) or \
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .,@<>-]*", ad["vendor"]) or \
                not isinstance(ad["repos"], dict) or \
                not ad["repos"] or not all(r in rels and isinstance(u, str) and re.fullmatch(REPO_URL, u) and
                                           n not in rels[r].get("repos", {}) for r, u in ad["repos"].items()):
            errs.append(f"{where}: addons.{n} needs a plain name, a plain vendor, and repos (host/path) for releases "
                        "the adapter has, on the rpm backend; optionally a marker package and module_hotfixes = true")
        elif not (isinstance(ad.get("libs", {}), dict) and all(
                r in ad["repos"] and isinstance(p, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", p)
                for r, p in ad.get("libs", {}).items())):
            errs.append(f"{where}: addons.{n}.libs must pin (sha256:<hex>) library tables for releases the add-on has "
                        "a repo for")
    if a.get("addons") and "{addons}" not in str(a.get("hop", {}).get("set_release", "")):
        errs.append(f"{where}: an adapter with addons must put {{addons}} in hop.set_release")
    for k in ("kernel_before", "kernel_after", "before_transaction"):
        if k in a.get("hop", {}) and not (isinstance(a["hop"][k], list) and all(isinstance(c, str) for c in a["hop"][k])):
            errs.append(f"{where}: hop.{k} must be a list of commands")
    for k in ("kernel_before", "kernel_after"):
        for c in a.get("hop", {}).get(k, []) if isinstance(a.get("hop", {}).get(k, []), list) else []:
            if isinstance(c, str) and not c.startswith("[ / -ef /proc/1/root ] || "):
                errs.append(f"{where}: hop.{k} commands must start with the live-root guard")
    errs += check_keys(a, where)
    errs += check_signed(a, where)
    errs += check_relocate(a, where)
    return errs


def armor_ok(t):
    """An ASCII-armoured public key that is safe inside the harness's printf '...': printable ASCII and newlines,
    no quote, % or backslash."""
    return isinstance(t, str) and t.startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----\n") and \
        t.rstrip("\n").endswith("\n-----END PGP PUBLIC KEY BLOCK-----") and \
        all(c == "\n" or " " <= c <= "~" for c in t) and not any(c in t for c in "'%\\")


def check_keys(a, where):
    """SPEC "Signed packages": [keys], releases.*.gpgkeys and addons.*.gpgkeys."""
    errs, keys = [], a.get("keys", {})
    if not isinstance(keys, dict) or keys and a.get("backend") != "rpm" or \
            not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", n) and armor_ok(t) for n, t in keys.items()):
        return [f"{where}: keys must map plain names to ASCII-armoured public keys (no ', % or \\), on the rpm backend"]
    if keys and "{keys}" not in str(a.get("hop", {}).get("set_release", "")):
        errs.append(f"{where}: an adapter with keys must put {{keys}} in hop.set_release")
    for r, rel in a.get("releases", {}).items():
        g = rel.get("gpgkeys", []) if isinstance(rel, dict) else []
        if not (isinstance(g, list) and all(isinstance(k, str) and k in keys for k in g)):
            errs.append(f"{where}: releases.{r}.gpgkeys must list names from [keys]")
        d = rel.get("drop_keys", []) if isinstance(rel, dict) else []
        if not (isinstance(d, list) and all(isinstance(k, str) and re.fullmatch(r"[0-9a-f]{8}", k) for k in d)):
            errs.append(f"{where}: releases.{r}.drop_keys must list short key ids (8 lowercase hex digits)")
    if any(isinstance(rel, dict) and rel.get("drop_keys") for rel in a.get("releases", {}).values()) and \
            "{drop_keys}" not in str(a.get("hop", {}).get("after", "")):
        errs.append(f"{where}: an adapter whose releases drop keys must put {{drop_keys}} in hop.after")
    for n, ad in a.get("addons", {}).items() if isinstance(a.get("addons", {}), dict) else ():
        g = ad.get("gpgkeys", {}) if isinstance(ad, dict) else {}
        if not (isinstance(g, dict) and all(r in ad.get("repos", {}) and isinstance(k, str) and k in keys
                                            for r, k in g.items())):
            errs.append(f"{where}: addons.{n}.gpgkeys must map releases the add-on has a repo for to names from [keys]")
    return errs


def check_signed(a, where):
    """SPEC "Signed packages", apt: releases.*.signed is true or false, and an adapter with a signed release writes
    its apt config per hop ({apt_conf} in hop.set_release) with the unsigned lines it drops (hop.apt_unsigned)."""
    errs, rels = [], a.get("releases", {}) if isinstance(a.get("releases"), dict) else {}
    signed = [r for r, rel in rels.items() if isinstance(rel, dict) and "signed" in rel]
    for r in signed:
        if not isinstance(rels[r]["signed"], bool) or a.get("backend") != "apt":
            errs.append(f"{where}: releases.{r}.signed must be true or false, on the apt backend")
    h = a.get("hop", {}) if isinstance(a.get("hop"), dict) else {}
    if signed and not ("{apt_conf}" in str(h.get("set_release", "")) and isinstance(h.get("apt_unsigned"), str)):
        errs.append(f"{where}: an adapter with signed releases must put {{apt_conf}} in hop.set_release and the "
                    "lines unsigned releases add in hop.apt_unsigned")
    if "apt_conf" in h and not (isinstance(h["apt_conf"], str) and not any(c in h["apt_conf"] for c in "'%\\")):
        errs.append(f"{where}: hop.apt_conf must be text without ', % or \\ (it is written with printf)")
    if "apt_unsigned" in h and not (isinstance(h["apt_unsigned"], str) and not any(c in h["apt_unsigned"] for c in "'%\\")):
        errs.append(f"{where}: hop.apt_unsigned must be text without ', % or \\ (it is written with printf)")
    return errs


# SPEC "Relocate": the harness's steps, in the order tools/vm.py runs them, then the commands it runs between boots
RELOCATE_STEPS = ("preflight", "refresh", "place", "copy", "fixup", "flip", "release", "cleanup")
RELOCATE_COMMANDS = ("booted", "arm", "arm_new", "commit_trial", "rollback_next", "rollback", "forward")


def check_relocate(a, where):
    """[relocate] and [relocate_grub_legacy] (GRUB legacy machines), each the same steps and commands."""
    errs = []
    for t in ("relocate", "relocate_grub_legacy"):
        r = a.get(t)
        if r is None:
            continue
        if not isinstance(r, dict) or set(r) != set(RELOCATE_STEPS + RELOCATE_COMMANDS):
            errs.append(f"{where}: {t} needs exactly {sorted(RELOCATE_STEPS + RELOCATE_COMMANDS)}")
            continue
        errs += [f"{where}: {t}.{k} must be a list of commands" for k in RELOCATE_STEPS
                 if not (isinstance(r[k], list) and r[k] and all(isinstance(c, str) for c in r[k]))]
        errs += [f"{where}: {t}.{k} must be a command" for k in RELOCATE_COMMANDS if not isinstance(r[k], str)]
    return errs


def booted_releases(a):
    """Every release a route can boot a machine into: the ladder after its first release, less may_skip."""
    ladder = a.get("ladder") if isinstance(a.get("ladder"), list) else []
    skip = a.get("may_skip") if isinstance(a.get("may_skip"), list) else []
    return [r for r in ladder[1:] if r not in skip]


def check_hardware(a, where):
    """SPEC "Hardware preflight": what a machine needs before a route boots it into each release."""
    h = a.get("hardware")
    if not isinstance(h, dict):
        return [f"{where}: missing the hardware table"]
    errs = []
    boot = h.get("boot")
    if not (isinstance(boot, list) and boot and all(b in ("bios", "uefi", "uefi-secureboot") for b in boot)):
        errs.append(f"{where}: hardware.boot must list the firmware modes proven, from bios, uefi and uefi-secureboot")
    if h.get("old_kernels") not in OLD_KERNELS:
        errs.append(f"{where}: hardware.old_kernels must be one of {list(OLD_KERNELS)}")
    if "autoremove_from" in h and not (h.get("old_kernels") == "autoremove" and isinstance(a.get("ladder"), list)
                                       and h["autoremove_from"] in a["ladder"]
                                       and isinstance(h["autoremove_from"], str)):
        errs.append(f"{where}: hardware.autoremove_from must name a release on the ladder, with old_kernels = "
                    f"\"autoremove\"")
    for r, t in h.items():
        if r in ("boot", "old_kernels", "autoremove_from"):
            continue
        if not isinstance(a.get("ladder"), list) or r not in a["ladder"] or not isinstance(t, dict):
            errs.append(f"{where}: hardware.{r} must be a table named for a release on the ladder")
            continue
        if set(t) - HARDWARE_KEYS:
            errs.append(f"{where}: hardware.{r} has unknown keys {sorted(set(t) - HARDWARE_KEYS)}")
        if t.get("cpu") not in CPU_LEVELS:
            errs.append(f"{where}: hardware.{r}.cpu must be one of {list(CPU_LEVELS)}")
        for k in ("ram_mib", "disk_mib", "boot_mib"):  # ram_mib is optional: some releases publish no minimum
            if (k != "ram_mib" or k in t) and (type(t.get(k)) is not int or t[k] < 1):
                errs.append(f"{where}: hardware.{r}.{k} must be a whole number of MiB")
        if not isinstance(t.get("drivers"), str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", t["drivers"]):
            errs.append(f"{where}: hardware.{r}.drivers must be the sha256 of its driver table")
        if "note" in t and not isinstance(t["note"], str):
            errs.append(f"{where}: hardware.{r}.note must be a string")
    missing = [r for r in booted_releases(a) if r not in h]
    if missing:
        errs.append(f"{where}: hardware has no table for {missing}, which a route can boot into")
    return errs


def check_runtimes(a, where):
    """SPEC "Runtime preflight": the versions of each legacy runtime every booted release ships ([] for none)."""
    rt = a.get("runtimes")
    if not isinstance(rt, dict):
        return [f"{where}: missing the runtimes table"]
    errs = []
    for r, t in rt.items():
        if not isinstance(a.get("ladder"), list) or r not in a["ladder"] or not isinstance(t, dict):
            errs.append(f"{where}: runtimes.{r} must be a table named for a release on the ladder")
            continue
        for k in RUNTIMES:
            v = t.get(k)
            if not (isinstance(v, list) and all(isinstance(x, str) and re.fullmatch(r"\d+\.\d+(\.\d+)?", x) for x in v)):
                errs.append(f"{where}: runtimes.{r}.{k} must list the versions the release ships ([] for none)")
        if not (isinstance(t.get("libs"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", t["libs"])):
            errs.append(f"{where}: runtimes.{r}.libs must be the sha256 of its library table")
        if set(t) - set(RUNTIMES) - {"libs"}:
            errs.append(f"{where}: runtimes.{r} has unknown keys {sorted(set(t) - set(RUNTIMES) - {'libs'})}")
    missing = [r for r in booted_releases(a) if r not in rt]
    if missing:
        errs.append(f"{where}: runtimes has no table for {missing}, which a route can boot into")
    return errs


def driver_table_errors(fam, a, where):
    """Each release's driver table is in the atlas (adapters/drivers/<family>/<release>.txt) at the pinned hash."""
    errs = []
    h = a.get("hardware")
    for r, t in (h if isinstance(h, dict) else {}).items():
        if r in ("boot", "old_kernels", "autoremove_from") or not isinstance(t, dict) or not isinstance(t.get("drivers"), str):
            continue
        p = f"{ROOT}/adapters/drivers/{fam}/{r}.txt"
        got = "sha256:" + hashlib.sha256(Path(p).read_bytes()).hexdigest() if os.path.isfile(p) else None
        if got != t["drivers"]:
            errs.append(f"{where}: hardware.{r}.drivers: adapters/drivers/{fam}/{r}.txt "
                        f"{'is missing' if got is None else 'has sha256 ' + got[7:19] + '...'}, not the pinned one")
    return errs


def library_table_errors(fam, a, where, root=None):
    """A library table isn't in git (tools/sonames.py): one that isn't here is fine, one that is (a release tarball's
    adapters/sonames/, a checkout's .wend/sonames/) is at the pinned hash. Releases pin theirs in runtimes.<r>.libs,
    add-ons theirs for a release in addons.<name>.libs.<r>."""
    root = root or ROOT
    errs = []
    pins = []
    for r, t in (a.get("runtimes") if isinstance(a.get("runtimes"), dict) else {}).items():
        if isinstance(t, dict) and isinstance(t.get("libs"), str):
            pins.append((r, f"runtimes.{r}.libs", t["libs"]))
    for n, ad in (a.get("addons") if isinstance(a.get("addons"), dict) else {}).items():
        libs = ad.get("libs") if isinstance(ad, dict) else None
        pins += [(f"{r}.{n}", f"addons.{n}.libs.{r}", p) for r, p in (libs if isinstance(libs, dict) else {}).items()
                 if isinstance(p, str)]
    for table, field, pin in pins:
        for p in (f"{root}/adapters/sonames/{fam}/{table}.txt.xz", f"{root}/.wend/sonames/{fam}/{table}.txt.xz"):
            if os.path.isfile(p):
                got = "sha256:" + hashlib.sha256(Path(p).read_bytes()).hexdigest()
                if got != pin:
                    errs.append(f"{where}: {field}: the library table {fam}/{table}.txt.xz here has sha256 "
                                f"{got[7:19]}..., not the pinned one")
                break
    return errs


def root_module_errors(root=None):
    """CI runs `wend` from the PR's checkout as root, and Python looks for modules next to the script it runs before
    anywhere else. The workflows pass -P, which stops that; this refuses the files it would have picked up anyway: a
    module or package at the top of the repo."""
    root = root or ROOT
    errs = []
    for n in sorted(os.listdir(root)):
        p = os.path.join(root, n)
        if os.path.isfile(p) and n.endswith((".py", ".pyc", ".pyw", ".so", ".pyd")):
            errs.append(f"{n}: a Python module at the repo root; tools go in tools/")
        elif os.path.isdir(p) and not n.startswith(".") and \
                any(os.path.isfile(os.path.join(p, f)) for f in ("__init__.py", "__init__.pyc")):
            errs.append(f"{n}/: a Python package at the repo root; tools go in tools/")
    return errs


def pes_errors(root=None):
    """SPEC "Package evolution data": each family's leapp-data extract is the pinned one and parses strictly."""
    import leappdata
    root = root or ROOT
    errs = [f"adapters/leapp/{fam}/manifest.toml: missing" for fam in leappdata.FAMILIES
            if not os.path.isfile(f"{root}/adapters/leapp/{fam}/manifest.toml")]
    for d in sorted(glob.glob(f"{root}/adapters/leapp/*/")):
        fam = os.path.basename(d.rstrip("/"))
        where = f"adapters/leapp/{fam}/manifest.toml"
        try:
            m = tomllib.loads(Path(f"{d}manifest.toml").read_text())
        except (OSError, tomllib.TOMLDecodeError) as e:
            errs.append(f"{where}: unreadable ({e})")
            continue
        files = m.get("files")
        if not (set(m) == {"upstream", "commit", "files"} and m["upstream"] == leappdata.UPSTREAM
                and isinstance(m["commit"], str) and re.fullmatch(r"[0-9a-f]{40}", m["commit"])
                and isinstance(files, dict) and set(files) == set(leappdata.SOURCES)):
            errs.append(f"{where}: must name leapp-data's upstream, a full commit id and [files.<source>] for every "
                        f"source, {sorted(leappdata.SOURCES)}")
            continue
        extra = {os.path.basename(p)[:-len(".jsonl")] for p in glob.glob(f"{d}*.jsonl")} - set(files)
        if extra:
            errs.append(f"{where}: {sorted(extra)} are in the directory but not pinned")
        for s, f in files.items():
            sha = re.compile(r"sha256:[0-9a-f]{64}")
            if not (isinstance(f, dict) and set(f) == {"path", "upstream_sha256", "sha256"}
                    and f["path"] == leappdata.SOURCES[s] and all(isinstance(f[k], str) and sha.fullmatch(f[k])
                                                                  for k in ("upstream_sha256", "sha256"))):
                errs.append(f"{where}: files.{s} must be path, upstream_sha256 and sha256 (sha256:<64 hex>)")
                continue
            p = f"{d}{s}.jsonl"
            raw = Path(p).read_bytes() if os.path.isfile(p) else None
            got = None if raw is None else "sha256:" + hashlib.sha256(raw).hexdigest()
            if got != f["sha256"]:
                errs.append(f"{where}: files.{s}: adapters/leapp/{fam}/{s}.jsonl "
                            f"{'is missing' if got is None else 'has sha256 ' + got[7:19] + '...'}, not the pinned one")
                continue
            try:
                head, _ = leappdata.parse(raw.decode(), f"adapters/leapp/{fam}/{s}.jsonl")
            except (ValueError, UnicodeDecodeError) as e:
                errs.append(str(e))
                continue
            if (head["commit"], head["source"], "sha256:" + head["sha256"]) != (m["commit"], s, f["upstream_sha256"]):
                errs.append(f"adapters/leapp/{fam}/{s}.jsonl: its header names another commit, source or upstream "
                            f"sha256 than {where}")
    return errs


def check_when(w, adapter, where, errs):
    if not isinstance(w, dict) or len(w) != 1:
        return errs.append(f"{where}: a predicate is a table with exactly one key, got {w!r}")
    (k, v), = w.items()
    if k in ("all", "any"):
        if not isinstance(v, list) or not v:
            return errs.append(f"{where}: '{k}' needs a non-empty list")
        for i, x in enumerate(v):
            check_when(x, adapter, f"{where}.{k}[{i}]", errs)
    elif k == "not":
        check_when(v, adapter, f"{where}.not", errs)
    elif k == "installed":
        if not isinstance(v, str) or not re.fullmatch(PKG, v):
            errs.append(f"{where}: bad package name {v!r}")
    elif k == "file":
        if not isinstance(v, str) or not re.fullmatch(ETC_PATH, v) or ".." in v:
            errs.append(f"{where}: 'file' must be a path under /etc, got {v!r}")
    elif k == "file-contains":
        if not isinstance(v, dict) or set(v) != {"path", "text"} or not all(isinstance(x, str) for x in v.values()) \
                or not re.fullmatch(ETC_PATH, v["path"]) or ".." in v["path"] or "'" in v["text"]:
            errs.append(f"{where}: 'file-contains' needs path (under /etc) and text (no single quotes)")
    elif k == "mysql-option":
        if not isinstance(v, dict) or not {"path", "key"} <= set(v) <= {"path", "key", "value"} \
                or not all(isinstance(x, str) for x in v.values()) \
                or not re.fullmatch(ETC_PATH, v["path"]) or ".." in v["path"] \
                or not re.fullmatch(MYSQL_KEY, v["key"]) or not re.fullmatch(MYSQL_VALUE, v.get("value", "")):
            errs.append(f"{where}: 'mysql-option' needs path (under /etc), key (lowercase, dashed) and optionally "
                        "value (no quotes, backslashes or spaces)")
    else:
        errs.append(f"{where}: unknown predicate {k!r}")


def installed_names(w):
    """Packages the precondition requires to be installed, positively (not under a 'not')."""
    k, v = next(iter(w.items()))
    if k == "installed":
        return {v}
    if k == "all":
        return set().union(*map(installed_names, v))
    if k == "any":
        sets = [installed_names(x) for x in v]
        return set.intersection(*sets) if all(sets) else set()
    return set()


def writable(path, adapter, allow="writable"):
    """On one of the adapter's allowlists: matches one of its globs, one directory level only. A glob in `path` (the
    paths of rpm.adopt-rpmnew) must name a subset of an allowed glob, so '*' only matches '*' there."""
    owned = list(adapter.get("harness_owned", [])) + ["/etc/wend/"]  # the box owner's secrets, on every family
    return not any(path.startswith(p) for p in owned) and any(
        fnmatch.fnmatchcase(path, g) and "/" not in path[len(g.rsplit("/", 1)[0]) + 1:]
        for g in adapter.get(allow, []))


def check_arg(name, spec, val, adapter, where, errs):
    """An adapter op's argument, by its spec: enum, pattern, list (of a pattern), path or paths (on one of the
    adapter's allowlists, named by the spec), table (string keys and values, each matching a pattern)."""
    vals = val.values() if isinstance(val, dict) else val if isinstance(val, list) else [val]
    if any(k in spec for k in ("pattern", "list", "table")) and not all(
            isinstance(x, str) and re.fullmatch(SAFE_VALUE, x) for x in vals):
        errs.append(f"{where}: {name} may only hold plain values ({SAFE_VALUE})")
    if "enum" in spec and val not in spec["enum"]:
        errs.append(f"{where}: {name} must be one of {spec['enum']}")
    if "pattern" in spec and not (isinstance(val, str) and re.fullmatch(spec["pattern"], val)):
        errs.append(f"{where}: {name}={val!r} does not match {spec['pattern']}")
    if "list" in spec and not (isinstance(val, list) and len(val) >= spec.get("min", 1) and
                               all(isinstance(x, str) and re.fullmatch(spec["list"], x) for x in val)):
        errs.append(f"{where}: {name} must be a list of at least {spec.get('min', 1)} strings matching {spec['list']}")
    if "path" in spec and not (isinstance(val, str) and re.fullmatch(ETC_PATH, val) and ".." not in val and
                               writable(val, adapter, spec["path"])):
        errs.append(f"{where}: {name}={val!r} is not on the {adapter['family']} adapter's {spec['path']} list")
    if "paths" in spec and not (isinstance(val, list) and val and all(
            isinstance(x, str) and re.fullmatch(ETC_GLOB, x) and ".." not in x and writable(x, adapter, spec["paths"])
            for x in val)):
        errs.append(f"{where}: {name} must be a list of paths on the {adapter['family']} adapter's {spec['paths']} list")
    if "table" in spec and not (isinstance(val, dict) and val and all(
            re.fullmatch(r"[A-Za-z0-9_]+", k) and isinstance(v, str) and re.fullmatch(spec["table"], v)
            for k, v in val.items())):
        errs.append(f"{where}: {name} must be a table of key = \"value\" with values matching {spec['table']}")


def check_step(s, adapter, where, errs):
    op = s.get("op")
    adapter_ops = adapter.get("ops", {})
    if op not in CORE_OPS and op not in adapter_ops:
        return errs.append(f"{where}: op {op!r} is not in the core vocabulary or the {adapter['family']} adapter")
    want = {"install": {"packages"}, "remove": {"packages", "purge"}, "repair": set(),
            "force-remove": {"packages", "force", "purge"}, "write-file": {"path", "content"},
            "pm-option": {"option"}}.get(op)
    if want is None:
        want = set(adapter_ops[op]["args"])
    got = set(s) - {"op"}
    if got != want:
        return errs.append(f"{where}: {op} takes exactly {sorted(want)}, got {sorted(got)}")
    if "packages" in want:
        if not isinstance(s["packages"], list) or not s["packages"] or \
                not all(isinstance(p, str) and re.fullmatch(PKG, p) for p in s["packages"]):
            errs.append(f"{where}: packages must be a non-empty list of package names")
    force = adapter["force"]
    if op == "force-remove" and not (isinstance(s["force"], list) and set(s["force"]) <= set(force)):
        errs.append(f"{where}: force may only use {sorted(force)}")
    if op == "write-file":
        if not isinstance(s["path"], str) or not re.fullmatch(ETC_PATH, s["path"]) or ".." in s["path"]:
            errs.append(f"{where}: write-file only writes under /etc")
        elif any(s["path"].startswith(p) for p in adapter.get("harness_owned", [])):
            errs.append(f"{where}: {s['path']} is owned by the harness")
        elif not writable(s["path"], adapter):
            errs.append(f"{where}: {s['path']} is not on the {adapter['family']} adapter's writable list")
        if not isinstance(s["content"], str) or "'" in s["content"] or "%" in s["content"]:
            errs.append(f"{where}: write-file content may not contain ' or %")
    if op in ("kv.set", "kv.unset") and isinstance(s.get("path"), str):
        kv = adapter.get("kv", {}).get(s["path"])
        keys = set(s["values"]) if op == "kv.set" and isinstance(s["values"], dict) else set(s.get("keys") or [])
        if not kv:
            errs.append(f"{where}: {s['path']} is not on the {adapter['family']} adapter's kv list")
        else:
            if op == "kv.set" and not kv.get("set"):
                errs.append(f"{where}: {s['path']} has sections; kv.set can't write it")
            if not keys <= set(kv["keys"]):
                errs.append(f"{where}: {s['path']} only allows keys {kv['keys']}, not {sorted(keys - set(kv['keys']))}")
    if op == "pm-option" and s["option"] not in adapter.get("pm_options", {}):
        errs.append(f"{where}: unknown pm-option {s['option']!r}")
    for a, spec in adapter_ops.get(op, {}).get("args", {}).items():
        check_arg(a, spec, s[a], adapter, where, errs)


def check_fix(doc, adapters, where):
    errs = []
    if doc.get("schema") != "wend.fix/0":
        return [f"{where}: schema must be 'wend.fix/0'"]
    allowed = {"schema", "family", "hop", "when", "pre", "post", "restores", "adds", "meta"}
    if set(doc) - allowed:
        errs.append(f"{where}: unknown fields {sorted(set(doc) - allowed)}")
    a = adapters.get(doc.get("family"))
    if not a:
        return errs + [f"{where}: unknown family {doc.get('family')!r}"]
    if doc.get("hop") not in a["ladder"][1:]:
        errs.append(f"{where}: hop {doc.get('hop')!r} is not a release on the {a['family']} ladder")
    if "when" not in doc:
        errs.append(f"{where}: every fix needs a 'when'")
    else:
        check_when(doc["when"], a, f"{where}.when", errs)
    steps = doc.get("pre", []) + doc.get("post", [])
    if not steps:
        errs.append(f"{where}: a fix with no steps does nothing")
    for ph in ("pre", "post"):
        for i, s in enumerate(doc.get(ph, [])):
            check_step(s, a, f"{where}.{ph}[{i}]", errs)
            if s.get("op") == "dpkg.reinstall" and a["family"] == "debian" and (
                    doc.get("hop") in ("lenny",) or ph == "pre" and doc.get("hop") == "squeeze"):
                errs.append(f"{where}.{ph}[{i}]: dpkg.reinstall needs squeeze's apt or later")
            if ph == "post" and s.get("op") == "service.record":
                # after the upgrade the SysV links are already gone, and the first record is the one that is kept
                errs.append(f"{where}.post[{i}]: service.record must run before the upgrade (pre)")
    # The stray-MySQL rule: whatever a fix installs, it installs in place of something that is installed now.
    if any(s.get("op") == "install" or s.get("reinstall") for s in steps) and not errs and \
            not installed_names(doc["when"]):
        errs.append(f"{where}: a fix that installs packages must be gated on 'installed' of the package it replaces")
    checks = set(a.get("checks", {}))
    for c in doc.get("restores", []):
        if c not in checks and not re.fullmatch(r"box:[a-z0-9-]+", c):
            errs.append(f"{where}: restores {c!r}, which is neither an adapter check nor box:<role>")
    if not isinstance(doc.get("adds", []), list):
        errs.append(f"{where}: adds must be a list of name families")
    installs = installed_families(doc)
    for f in doc.get("adds", []) if isinstance(doc.get("adds", []), list) else []:
        if not isinstance(f, str) or not re.fullmatch(FAMILY, f):
            errs.append(f"{where}: adds {f!r}, which is not a name family ({FAMILY})")
        elif f not in installs:  # a fix may only declare what it installs itself, so review sees both together
            errs.append(f"{where}: adds {f!r}, but none of the fix's own install steps installs a package of that family")
    m = doc.get("meta", {})
    if not m.get("name") or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", m["name"]):
        errs.append(f"{where}: meta.name must be a lowercase slug")
    if os.path.basename(where)[:-5] != m.get("name") or os.path.basename(os.path.dirname(where)) != doc.get("hop"):
        errs.append(f"{where}: file must live at fixes/<family>/<hop>/<meta.name>.toml")
    return errs


def check_route(doc, fixes_by_id, adapters, where):
    errs = []
    if doc.get("schema") != "wend.route/0":
        return [f"{where}: schema must be 'wend.route/0'"]
    a = adapters.get(doc.get("family"))
    if not a:
        return [f"{where}: unknown family"]
    lad = a["ladder"]
    if doc["from"] not in lad or doc["to"] not in lad or lad.index(doc["from"]) >= lad.index(doc["to"]):
        return [f"{where}: from/to must be releases on the ladder, in order"]
    hops = lad[lad.index(doc["from"]) + 1: lad.index(doc["to"]) + 1]
    # every release in between, in order. The adapter may let a route pass through a release in one hop
    # (`may_skip`): EL8 is only ever a bootstrap step between EL7 and EL9.
    skip, got = a.get("may_skip", []), doc.get("hops")
    if not isinstance(got, list) or not got or got[-1] != doc["to"] or \
            [h for h in hops if h in got] != got or any(h not in got and h not in skip for h in hops):
        errs.append(f"{where}: hops must be every release from {doc['from']} to {doc['to']}: {hops}" +
                    (f" (this adapter lets a route skip {skip})" if skip else ""))
        return errs
    if doc.get("finish", {}).get("prune_obsolete") and not {"obsolete", "autoremove"} <= set(a.get("hop", {})):
        errs.append(f"{where}: prune_obsolete needs hop.obsolete and hop.autoremove, which the {a['family']} "
                    "adapter doesn't have")
    for ref in doc.get("fixes", []):
        f = fixes_by_id.get(ref["id"])
        if not f:
            errs.append(f"{where}: no fix with id {ref['id']} (named {ref.get('name')}); edited fixes get new ids")
        elif f["meta"]["name"] != ref.get("name"):
            errs.append(f"{where}: {ref['id'][:19]} is {f['meta']['name']}, not {ref.get('name')}")
        elif f["hop"] not in got:
            errs.append(f"{where}: {ref['name']} applies on {f['hop']}, outside this route")
    return errs


def check_box(doc, adapters, where):
    errs = []
    if doc.get("schema") != "wend.box/0":
        return [f"{where}: schema must be 'wend.box/0'"]
    a = adapters.get(doc.get("family"))
    if not a or rung(a, doc.get("release")) not in a["ladder"]:
        errs.append(f"{where}: unknown family or release")
    for k in ("packages", "customize", "roles"):
        if k not in doc:
            errs.append(f"{where}: missing {k}")
    if "roles" in doc and not (isinstance(doc["roles"], dict) and all(isinstance(v, str) and v.strip()
                                                                       for v in doc["roles"].values())):
        errs.append(f"{where}: [roles] is a table of shell strings")
    if not set(doc.get("isolate", [])) <= set(doc.get("roles", {})):
        errs.append(f"{where}: isolate names roles the box does not have")
    vm = doc.get("vm", {})  # tools/vm.py (SPEC "VM tier")
    if not isinstance(vm, dict) or set(vm) - {"ssh_port", "skip", "live", "pockets", "root_fs", "permissive_only"}:
        errs.append(f"{where}: [vm] takes only ssh_port, skip, live, pockets, root_fs and permissive_only")
    elif not isinstance(vm.get("pockets", []), list) or not all(isinstance(p, str) for p in vm.get("pockets", [])) or \
            not set(vm.get("pockets", [])) <= {"updates", "security", "backports"} or \
            len(set(vm.get("pockets", []))) != len(vm.get("pockets", [])) or \
            (vm.get("pockets") and "updates" not in vm["pockets"]) or \
            (vm.get("pockets") and not adapters.get(doc.get("family"), {}).get("releases", {}).get(
                doc.get("release"), {}).get("install", {}).get("release_pocket_only")):
        errs.append(f"{where}: [vm] pockets lists updates, and security and/or backports beside it, once each, and only on a "
                    "release whose VM install is release_pocket_only")
    elif "root_fs" in vm and not (isinstance(fs := (adapters.get(doc.get("family"), {}).get("releases", {})
                                                    .get(doc.get("release")) or {}).get("install", {}).get("root_fs", []),
                                             list) and vm["root_fs"] in fs):
        errs.append(f"{where}: [vm] root_fs must be one its release's installer makes (releases.<release>.install.root_fs)")
    elif type(vm.get("ssh_port", 22)) is not int or not 0 < vm.get("ssh_port", 22) < 65536 or \
            not isinstance(vm.get("skip", []), list) or not all(isinstance(r, str) for r in vm.get("skip", [])) or \
            not set(vm.get("skip", [])) <= set(doc.get("roles", {})) or not isinstance(vm.get("live", {}), dict) or \
            not all(isinstance(c, str) and c.strip() for c in vm.get("live", {}).values()) or \
            not set(vm.get("skip", [])) <= set(vm.get("live", {})):
        errs.append(f"{where}: [vm] needs an integer ssh_port, skip naming roles the box has, and a live shell string "
                    "for every skipped role")
    elif not isinstance(vm.get("permissive_only", []), list) or \
            not all(isinstance(n, str) for n in vm.get("permissive_only", [])) or \
            not set(vm.get("permissive_only", [])) <= set(doc.get("roles", {})) | set(vm.get("live", {})):
        errs.append(f"{where}: [vm] permissive_only names roles or live checks the box has")
    if "shelter" in doc:
        errs += check_shelter(doc["shelter"], f"{where}: shelter")
    errs += [f"{where}: {e}" for e in box_shell_errors(doc)]
    return errs


# A box's shell strings fail only once a box is installed if they don't parse, so parse them here. [vm].live runs over
# ssh in root's login shell, bash. customize, start_hook and the roles run under /bin/sh, which is bash on EL and dash
# on Debian and Ubuntu, so those get dash too there.
def _table(x):
    return x if isinstance(x, dict) else {}  # a malformed one is check_box's error to report, not a crash here


def box_shell_errors(doc):
    vm = doc.get("vm", {}) if isinstance(doc.get("vm", {}), dict) else {}
    sh = ("bash", "dash") if doc.get("family") in ("debian", "ubuntu") else ("bash",)
    named = [("customize", doc.get("customize"), sh), ("start_hook", doc.get("start_hook"), sh)] + \
        [(f"role {k}", v, sh) for k, v in _table(doc.get("roles")).items()] + \
        [(f"[vm].live {k}", v, ("bash",)) for k, v in _table(vm.get("live")).items()]
    errs = []
    for name, s, shells in named:
        if not isinstance(s, str):
            continue
        for x in shells:
            if not shutil.which(x):
                if x != "dash":  # dash is no requirement (docs/authoring.md); CI's runner has it, so the gate still holds there
                    errs.append(f"{name} can't be parsed: no {x} here (install the {x} package)")
                continue
            r = subprocess.run([x, "-n", "-c", s], capture_output=True, text=True)
            if r.returncode:
                errs.append(f"{name} doesn't parse under {x}: {r.stderr.strip().splitlines()[0][:200]}")
    return errs


# SPEC "Sheltering an app": a box's [shelter.<app>] tables, the owner's confirmed plan. Every value lands in commands
# tools/shelter.py writes and runs as root, and in unit files, so each is held to a plain shape here.
SHELTER_APP = r"[a-z][a-z0-9]{0,30}"
SHELTER_KEYS = {"code", "data", "user", "unit", "cron", "sockets", "ports", "egress"}
ABS_PATH = r"(/[A-Za-z0-9_+-][A-Za-z0-9_.+-]*)+"  # no segment starts with a dot: no "." or "..", nothing hidden
USER = r"[a-z_][a-z0-9_-]{0,31}"
SERVICE_UNIT = r"[A-Za-z0-9][A-Za-z0-9_.@-]*\.service"
CRON_LINE = r"[A-Za-z0-9_./=:@,*+-]+( [A-Za-z0-9_./=:@,*+-]+)+"  # single spaces; no %, quotes, $ or redirects
CODE_UNDER = ("/opt/", "/srv/", "/home/", "/var/", "/usr/local/")
DATA_UNDER = ("/opt/", "/srv/", "/home/", "/var/")
PUBLISH = r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3}):(\d{1,5})"


def check_shelter(sh, where):
    import shelter  # tools/shelter.py: the same cron translation start runs
    if not isinstance(sh, dict) or not sh:
        return [f"{where} must be a table of apps, [shelter.<app>]"]
    errs = []
    for app, p in sh.items():
        w = f"{where}.{app}"
        if not re.fullmatch(SHELTER_APP, app):
            errs.append(f"{w}: an app's name is lowercase letters and digits ({SHELTER_APP})")
        if not isinstance(p, dict):
            errs.append(f"{w} must be a table")
            continue
        if set(p) - SHELTER_KEYS or not {"code", "data", "user", "unit"} <= set(p):
            errs.append(f"{w} takes code, data, user and unit, and optionally cron, sockets, ports and egress; "
                        f"got {sorted(p)}")
            continue
        path = lambda x, under: isinstance(x, str) and re.fullmatch(ABS_PATH, x) and x.startswith(under)  # noqa: E731
        if not path(p["code"], CODE_UNDER):
            errs.append(f"{w}.code must be a plain absolute path under {', '.join(CODE_UNDER)}")
        if not isinstance(p["data"], list) or not all(path(x, DATA_UNDER) for x in p["data"]):
            errs.append(f"{w}.data must list plain absolute paths under {', '.join(DATA_UNDER)}")
        elif isinstance(p["code"], str) and any(x == p["code"] or x.startswith(p["code"] + "/") or
                                                p["code"].startswith(x + "/") for x in p["data"]):
            errs.append(f"{w}.data overlaps the code tree, which is mounted read-only")
        if not isinstance(p["user"], str) or not re.fullmatch(USER, p["user"]) or p["user"] == "root":
            errs.append(f"{w}.user must be the app's own user ({USER}), not root")
        if not isinstance(p["unit"], str) or not re.fullmatch(SERVICE_UNIT, p["unit"]) or \
                p["unit"].startswith("wend-"):
            errs.append(f"{w}.unit must name the app's own service unit ({SERVICE_UNIT})")
        cron = p.get("cron", [])
        if not isinstance(cron, list) or not all(isinstance(c, dict) and set(c) == {"user", "line"} for c in cron):
            errs.append(f"{w}.cron must be a list of {{ user, line }} tables")
        else:
            for i, c in enumerate(cron):
                if not isinstance(c["user"], str) or not re.fullmatch(USER, c["user"]):
                    errs.append(f"{w}.cron[{i}].user must be a user name ({USER})")
                elif c["user"] != p.get("user"):  # one identity per shelter: discovery and the timer run as it
                    errs.append(f"{w}.cron[{i}].user must be the app's user ({p.get('user')!r}); "
                                "shelter another user's jobs as an app of their own")
                if not isinstance(c["line"], str) or not re.fullmatch(CRON_LINE, c["line"]):
                    errs.append(f"{w}.cron[{i}].line must be the crontab line exactly, in plain words ({CRON_LINE})")
                    continue
                try:
                    _, cmd = shelter.cron_calendar(c["line"])
                except ValueError as e:
                    errs.append(f"{w}.cron[{i}].line: its schedule doesn't translate exactly to a timer ({e})")
                    continue
                if not re.fullmatch(shelter.CMD, cmd):
                    errs.append(f"{w}.cron[{i}].line: the command must start with an absolute interpreter path")
        socks = p.get("sockets", [])
        if not isinstance(socks, list) or not all(isinstance(x, str) and re.fullmatch(ABS_PATH, x) for x in socks):
            errs.append(f"{w}.sockets must list plain absolute paths")
        elif len({os.path.dirname(x) for x in socks}) != len(socks):
            errs.append(f"{w}.sockets: one socket per directory (each directory is mounted from its own proxy)")
        ports = p.get("ports", [])
        m = [re.fullmatch(PUBLISH, x) if isinstance(x, str) else None for x in ports] if isinstance(ports, list) else [None]
        if not all(x and all(int(o) < 256 for o in x.groups()[:4]) and 0 < int(x.group(5)) < 65536 for x in m):
            errs.append(f"{w}.ports must list address:port strings (127.0.0.1:8080)")
        elif not all(x.split(":")[0] in ("127.0.0.1", "0.0.0.0") for x in ports):
            # inside the shelter the host's other addresses don't exist, so a program bound to one can't start there
            errs.append(f"{w}.ports: only 127.0.0.1 (served into the shelter's own loopback) or 0.0.0.0 (published)")
        egress = p.get("egress", [])  # the TCP destinations the owner opted in to (SPEC: private by default)
        m = [re.fullmatch(PUBLISH, x) if isinstance(x, str) else None for x in egress] if isinstance(egress, list) else [None]
        if not all(x and all(int(o) < 256 for o in x.groups()[:4]) and 0 < int(x.group(5)) < 65536 for x in m):
            errs.append(f"{w}.egress must list address:port strings (192.0.2.10:443)")
    return errs


def check_run(doc, routes_by_id, boxes, where):
    errs = []
    if doc.get("schema") != "wend.run/0":
        return [f"{where}: schema must be 'wend.run/0'"]
    # A run of a route id that no longer exists is history (the route was edited since). It stays, unchecked.
    if doc.get("box") not in boxes:
        errs.append(f"{where}: run refers to unknown box {doc.get('box')}")
    if doc.get("result") not in ("pass", "fail"):
        errs.append(f"{where}: result must be pass or fail")
    return errs


def decoy_errors(runs, routes_by_id, fixes_by_id):
    """On a passing run of a route, each pinned fix fired on exactly the boxes it claims and stayed off the rest."""
    errs = []
    for p, run in runs.items():
        route = routes_by_id.get(run.get("route"))
        if not route or run.get("result") != "pass":
            continue
        fired = {i for h in run["hops"] for i in h["fired"]}
        for ref in route["fixes"]:
            f = fixes_by_id.get(ref["id"])
            if not f:
                continue
            claims = run["box"] in f["meta"].get("fires_on", [])
            if (ref["id"] in fired) != claims:
                errs.append(f"{os.path.relpath(p, ROOT)}: {ref['name']} " +
                            ("fired on a box it does not claim (decoy hit)" if not claims else "claims this box but did not fire"))
    return errs


_ADAPTERS = {}


def starts(box, route, adapters=None):
    """A route is replayed on the boxes of its family that start at its `from` (tools/affected.py, CONTRIBUTING.md),
    or at a release that joins the ladder there (an sl7 box takes the centos7 routes). A box that starts elsewhere
    can't walk it: a centos7 box can't take a centos5 route's hop to centos6."""
    if adapters is None:
        if not _ADAPTERS:
            _ADAPTERS.update(load_adapters())
        adapters = _ADAPTERS
    return box.get("family") == route.get("family") and \
        rung(adapters.get(box.get("family")), box.get("release")) == route.get("from")


def pairing_errors(routes, boxes, fixes):
    """CI replays a route only where it starts, so a route with no box at its `from` would be replayed nowhere, and a
    fix claiming a box that no route pinning it is replayed on would have that claim never checked."""
    errs = []
    pinned_by = {}
    for p, r in routes.items():
        if not any(starts(b, r) for b in boxes.values()):
            errs.append(f"{os.path.relpath(p, ROOT)}: no {r.get('family')} box starts at {r.get('from')}, so CI would "
                        "replay this route nowhere; add the box first (docs/authoring.md)")
        for ref in r.get("fixes", []):
            pinned_by.setdefault(ref.get("id"), []).append(r)
    for p, f in fixes.items():
        rs = pinned_by.get(content_id(f), [])
        for b in f.get("meta", {}).get("fires_on", []):
            if b not in boxes:
                errs.append(f"{os.path.relpath(p, ROOT)}: fires_on names {b}, which is not a box")
            elif rs and not any(starts(boxes[b], r) for r in rs):
                errs.append(f"{os.path.relpath(p, ROOT)}: fires_on names {b}, which starts where no route pinning "
                            "this fix starts, so CI never replays it there")
    return errs


# ---------- compiling: the backends in backends.py; the lab's ol.py/co.py are the references ----------

def compile_when(w, family="debian"):
    """ol.py's precondition language (for tools/port_oldlinux.py). The harness uses the adapter's [predicates]."""
    k, v = next(iter(w.items()))
    if k == "installed":
        return f"dpkg -s {v}"
    if k == "file":
        return f"test -f {v}"
    if k == "file-contains":
        return f"grep -q '{v['text']}' {v['path']}"
    if k == "not":
        return "! " + compile_when(v)
    raise ValueError(f"'{k}' has no single-command form in ol.py's precondition language")


def compile_step(s, adapter, release=None):
    """The shell one step runs on the hop that arrives at `release` (the apt backend doesn't need it)."""
    return backends.of(adapter).step(s, adapter, release)


def compile_fix(doc, adapter):
    out = {"pre": [compile_step(s, adapter, doc["hop"]) for s in doc.get("pre", [])],
           "post": [compile_step(s, adapter, doc["hop"]) for s in doc.get("post", [])]}
    if adapter.get("backend", "apt") != "apt":
        return {"when": backends.pred_sh(doc["when"], adapter), **out}
    try:
        return {"when": compile_when(doc["when"]), **out}  # ol.py's form, for the port's round-trip proof
    except ValueError:  # all/any, mysql-option: no ol.py form, so the adapter's template
        return {"when": backends.pred_sh(doc["when"], adapter), **out}


# ---------- main ----------

def load_all(also_runs=None):
    adapters = load_adapters()
    fixes = {p: tomllib.loads(Path(p).read_text()) for p in sorted(glob.glob(f"{ROOT}/fixes/*/*/*.toml"))}
    routes = {p: tomllib.loads(Path(p).read_text()) for p in sorted(glob.glob(f"{ROOT}/routes/*/*.toml"))}
    boxes = {os.path.relpath(os.path.dirname(p), f"{ROOT}/boxes"): tomllib.loads(Path(p).read_text())
             for p in sorted(glob.glob(f"{ROOT}/boxes/*/*/box.toml"))}
    runs = {p: json.loads(Path(p).read_text()) for p in sorted(glob.glob(f"{ROOT}/runs/**/*.json", recursive=True))}
    if also_runs:  # ./wend verify's fresh local runs: decoy evidence, never filed (CONTRIBUTING.md, "How runs land")
        runs.update({p: json.loads(Path(p).read_text()) for p in sorted(glob.glob(f"{also_runs}/**/*.json", recursive=True))})
    return adapters, fixes, routes, boxes, runs


def repin_routes(routes, fixes, root=ROOT):
    """Update route fix pins after editing fixes, keyed by (family, name) scoped to the route's hops."""
    by_id = {content_id(d): d for d in fixes.values()}
    by_fn = {}
    for d in fixes.values():
        by_fn.setdefault((d["family"], d["meta"]["name"]), []).append((d["hop"], content_id(d)))
    changed, errs = [], []
    for p, d in routes.items():
        text = Path(p).read_text()
        for ref in d["fixes"]:
            cur = by_id.get(ref["id"])
            if cur and cur["family"] == d["family"] and cur["hop"] in d["hops"]:
                continue
            cands = [cid for hop, cid in by_fn.get((d["family"], ref["name"]), ()) if hop in d["hops"]]
            if len(cands) == 1 and cands[0] != ref["id"]:
                text = text.replace(f'id = "{ref["id"]}"', f'id = "{cands[0]}"')
                changed.append(f"{os.path.relpath(p, root)}: {ref['name']} {ref['id'][:19]} -> {cands[0][:19]}")
            elif len(cands) > 1:
                errs.append(f"{os.path.relpath(p, root)}: {ref['name']} matches {len(cands)} fixes on this route")
        Path(p).write_text(text)
    return changed, errs


def main(argv):
    adapters, fixes, routes, boxes, runs = load_all(
        os.path.abspath(argv[argv.index("--also-runs") + 1]) if "--also-runs" in argv else None)
    if "--compile" in argv:
        p = os.path.abspath(argv[argv.index("--compile") + 1])
        print(json.dumps(compile_fix(fixes[p], adapters[fixes[p]["family"]]), indent=1))
        return 0
    if "--repin" in argv:
        changed, rerrs = repin_routes(routes, fixes)
        for line in changed + [f"ERROR {e}" for e in rerrs]:
            print(line)
        return 1 if rerrs else 0
    errs = []
    for fam, a in adapters.items():
        errs += check_adapter(a, f"adapters/{fam}.toml")
        errs += driver_table_errors(fam, a, f"adapters/{fam}.toml")
        errs += library_table_errors(fam, a, f"adapters/{fam}.toml")
    errs += pes_errors()
    errs += root_module_errors()
    by_id = {}
    for p, d in fixes.items():
        rel = os.path.relpath(p, ROOT)
        e = check_fix(d, adapters, rel)
        errs += e
        i = content_id(d)
        if i in by_id:
            errs.append(f"{rel}: same content as {by_id[i][0]}; one fix, one file")
        by_id[i] = (rel, d)
    fixes_by_id = {i: d for i, (_, d) in by_id.items()}
    routes_by_id = {}
    for p, d in routes.items():
        errs += check_route(d, fixes_by_id, adapters, os.path.relpath(p, ROOT))
        routes_by_id[content_id(d)] = d
    for b, d in boxes.items():
        errs += check_box(d, adapters, f"boxes/{b}/box.toml")
    for p, d in runs.items():
        errs += check_run(d, routes_by_id, boxes, os.path.relpath(p, ROOT))
    errs += decoy_errors(runs, routes_by_id, fixes_by_id)
    errs += pairing_errors(routes, boxes, fixes)
    if "--ids" in argv:
        for i, (rel, _) in by_id.items():
            print(i[:19], rel)
        for p, d in routes.items():
            print(content_id(d)[:19], os.path.relpath(p, ROOT))
    for e in errs:
        print("ERROR", e)
    print(f"{len(fixes)} fixes, {len(routes)} routes, {len(boxes)} boxes, {len(runs)} runs: "
          + ("ok" if not errs else f"{len(errs)} errors"))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
