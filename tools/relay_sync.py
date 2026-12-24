"""Unattended Git transport for maintainers of the Relay checkout."""
import argparse
import os
import re
import subprocess
import sys


ORIGIN = "https://github.com/dr3whop/Relay-PC.git"


def _git(*args):
    env = dict(os.environ, GCM_INTERACTIVE="0", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https")
    for key in ("GIT_ASKPASS", "SSH_ASKPASS"):
        env.pop(key, None)
    result = subprocess.run(
        ["git.exe" if os.name == "nt" else "git", "-c", "credential.interactive=false",
         "-c", "core.askPass=", *args],
        stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=120, check=True,
    )
    return result.stdout.decode("utf-8", "replace").strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("heads").add_argument("branch", nargs="?")
    actions.add_parser("fetch").add_argument("branch", nargs="?", default="main")
    push = actions.add_parser("push")
    push.add_argument("branch")
    push.add_argument("revision", help="Full tested commit at HEAD")
    args = parser.parse_args(argv)
    try:
        ref = f"refs/heads/{args.branch}"
        if args.branch is not None:
            _git("check-ref-format", ref)
        if _git("remote", "get-url", "--all", "origin") != ORIGIN:
            raise ValueError("Check the Relay HTTPS origin.")
        if args.action == "heads":
            print(_git("ls-remote", "--heads", "origin", *([ref] if args.branch else [])))
        elif args.action == "fetch":
            _git("fetch", "--no-tags", "--no-recurse-submodules", "origin",
                 f"{ref}:refs/remotes/origin/{args.branch}")
        else:
            if _git("remote", "get-url", "--push", "--all", "origin") != ORIGIN:
                raise ValueError("Check the Relay push destination.")
            if (args.branch.lower() == "main" or not re.fullmatch("[0-9a-f]{40}", args.revision)
                    or _git("rev-parse", "--verify", "HEAD") != args.revision):
                raise ValueError("Choose a pull request branch and the full tested commit at HEAD.")
            _git("push", "--no-follow-tags", "--recurse-submodules=no", "origin",
                 f"{args.revision}:{ref}")
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError):
        print("Unattended Git command failed. Check the branch and access through the GitHub connection.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
