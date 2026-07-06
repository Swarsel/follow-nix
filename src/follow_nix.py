#!/usr/bin/env python3
import argparse
import json
import pathlib
import subprocess
import sys


def resolve(lock, spec):
    if isinstance(spec, str):
        return spec
    cur = lock["root"]
    for name in spec:
        cur = resolve(lock, lock["nodes"][cur]["inputs"][name])
    return cur


def orig(lock, node):
    return lock["nodes"][node].get("original", {})


def key(o):
    repo = (o.get("repo") or "").lower()
    return (
        o.get("type"),
        (o.get("owner") or "").lower(),
        "git-hooks.nix" if repo == "pre-commit-hooks.nix" else repo,
    )


def ref(o):
    r = o.get("ref") or ""
    return (
        "unstable"
        if r.removesuffix("-small") in ("nixos-unstable", "nixpkgs-unstable")
        else r
    )


def show(o):
    name = (
        "/".join(filter(None, [o.get("owner"), o.get("repo")]))
        or o.get("url")
        or o.get("id")
        or o.get("path")
        or "?"
    )
    pin = o.get("ref") or (o.get("rev") or "")[:12]
    return name + (f"@{pin}" if pin else "")


def nix_fetch(specs):
    payload = json.dumps(specs).replace("${", "''${")
    expr = (
        "builtins.toJSON (builtins.mapAttrs (_: s: (builtins.fetchTree s).outPath) "
        f"(builtins.fromJSON ''{payload}''))"
    )
    proc = subprocess.run(
        [
            "nix",
            "--extra-experimental-features",
            "nix-command flakes",
            "eval",
            "--raw",
            "--expr",
            expr,
        ],
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout) if proc.returncode == 0 else None


def fetch_sources(specs):
    batch = nix_fetch(specs)
    if batch is not None:
        return batch, []
    paths, skipped = {}, []
    for alias, spec in specs.items():
        single = nix_fetch({alias: spec})
        if single is None:
            skipped.append(alias)
        else:
            paths.update(single)
    return paths, skipped


def analyze(lockfile, check_overrides):
    lock = json.loads(lockfile.read_text())
    nodes = lock["nodes"]
    root = nodes[lock["root"]]["inputs"]
    rootby = {}
    for alias in root:
        n = resolve(lock, root[alias])
        k = key(orig(lock, n))
        if k[0] in ("github", "gitlab", "sourcehut") and k[2]:
            rootby.setdefault(k, []).append((alias, n))
    candidates, followed = [], {}
    for alias in sorted(root):
        n = resolve(lock, root[alias])
        for iname, ispec in (nodes[n].get("inputs") or {}).items():
            if isinstance(ispec, list):
                followed.setdefault(alias, []).append((iname, ispec))
                continue
            hit = rootby.get(key(orig(lock, ispec)))
            if hit and ispec not in [x[1] for x in hit]:
                candidates.append(
                    {
                        "input": alias,
                        "name": iname,
                        "targets": [x[0] for x in hit],
                        "upstream": show(orig(lock, ispec)),
                    }
                )
    overrides, skipped = [], []
    if check_overrides and followed:
        paths, skipped = fetch_sources(
            {a: nodes[resolve(lock, root[a])]["locked"] for a in followed}
        )
        for alias, lst in sorted(followed.items()):
            if alias not in paths:
                continue
            xlockfile = pathlib.Path(paths[alias]) / "flake.lock"
            if not xlockfile.exists():
                continue
            xlock = json.loads(xlockfile.read_text())
            for iname, fpath in lst:
                tnode = resolve(lock, fpath)
                xspec = xlock["nodes"][xlock["root"]]["inputs"].get(iname)
                if xspec is None:
                    continue
                t_o, u_o = orig(lock, tnode), orig(xlock, resolve(xlock, xspec))
                msgs = []
                if key(u_o)[2] and key(u_o) != key(t_o):
                    msgs.append("different repo")
                if ref(u_o) and ref(t_o) and ref(u_o) != ref(t_o):
                    msgs.append(f"upstream pins ref {u_o['ref']}")
                if u_o.get("rev") and u_o["rev"] != nodes[tnode].get("locked", {}).get(
                    "rev"
                ):
                    msgs.append(f"upstream pins rev {u_o['rev'][:12]}")
                if msgs:
                    overrides.append(
                        {
                            "input": alias,
                            "name": iname,
                            "follows": show(t_o),
                            "upstream": show(u_o),
                            "reasons": msgs,
                        }
                    )
    return candidates, overrides, skipped


def main():
    parser = argparse.ArgumentParser(
        prog="follow-nix",
        description="Report flake inputs that could follow a root input, "
        "and existing follows that override an upstream pin",
    )
    parser.add_argument(
        "flake", nargs="?", default=".", help="path to the flake directory (default: .)"
    )
    parser.add_argument(
        "--json", action="store_true", help="emit machine-readable JSON"
    )
    parser.add_argument(
        "--no-overrides",
        action="store_true",
        help="skip the override check (no store/network access, candidates only)",
    )
    parser.add_argument(
        "--fail-on",
        choices=["never", "candidates", "overrides", "any"],
        default="never",
        help="exit non-zero when findings of this kind exist (default: never)",
    )
    args = parser.parse_args()
    lockfile = pathlib.Path(args.flake) / "flake.lock"
    if not lockfile.exists():
        sys.exit(f"no flake.lock found at {lockfile}")
    candidates, overrides, skipped = analyze(lockfile, not args.no_overrides)
    if args.json:
        print(
            json.dumps(
                {"candidates": candidates, "overrides": overrides, "skipped": skipped},
                indent=2,
            )
        )
    else:
        print("Follow candidates:")
        for c in candidates:
            print(
                f"  {c['input']}.{c['name']} -> {' | '.join(c['targets'])} (upstream: {c['upstream']})"
            )
        if not candidates:
            print("  none")
        if not args.no_overrides:
            print("Override warnings:")
            for o in overrides:
                print(
                    f"  {o['input']}.{o['name']} follows {o['follows']} "
                    f"but upstream declares {o['upstream']} ({'; '.join(o['reasons'])})"
                )
            if not overrides:
                print("  none")
            for alias in skipped:
                print(
                    f"  ! {alias}: source fetch failed, override check skipped",
                    file=sys.stderr,
                )
    failing = {
        "never": False,
        "candidates": bool(candidates),
        "overrides": bool(overrides),
        "any": bool(candidates or overrides),
    }[args.fail_on]
    sys.exit(1 if failing else 0)


if __name__ == "__main__":
    main()
