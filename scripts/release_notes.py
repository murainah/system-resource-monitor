"""Validate stable release tags and generate notes from reachable Git history."""

import argparse
import os
import re
import subprocess
import tomllib
from pathlib import Path

TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def git(*arguments):
    """Run a read-only Git command in the checked-out repository."""
    return subprocess.check_output(["git", *arguments], text=True).strip()


def validate(tag):
    """Require a stable version tag matching package metadata and this commit."""
    if not TAG.fullmatch(tag):
        raise ValueError("Release tag must be vMAJOR.MINOR.PATCH without leading zeros")
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    if tag != f"v{version}":
        raise ValueError("Release tag does not match the package version")
    head = git("rev-parse", "HEAD")
    if git("rev-parse", f"refs/tags/{tag}^{{commit}}") != head:
        raise ValueError("Release tag does not point to the checked-out commit")
    if (
        os.environ.get("GITHUB_SHA")
        and git("rev-parse", f"{os.environ['GITHUB_SHA']}^{{commit}}") != head
    ):
        raise ValueError("Checkout does not match the triggering workflow commit")


def changelog(tag):
    """Use the highest lower stable version reachable from the tagged commit.

    Exclude the current tag and aliases on the current commit. Without an older
    reachable version, include the full history of the tagged commit.
    """
    current = tuple(map(int, TAG.fullmatch(tag).groups()))
    candidates = []
    for candidate in git("tag", "--merged", "HEAD").splitlines():
        match = TAG.fullmatch(candidate)
        if match and tuple(map(int, match.groups())) < current:
            if git("rev-parse", f"refs/tags/{candidate}^{{commit}}") != git(
                "rev-parse", "HEAD"
            ):
                candidates.append((tuple(map(int, match.groups())), candidate))
    previous = max(candidates)[1] if candidates else None
    revision = f"{previous}..HEAD" if previous else "HEAD"
    commits = git("log", "--reverse", "--format=- %s (%h)", revision)
    scope = (
        f"Changes since {previous}" if previous else "Initial release — full history"
    )
    return f"# System Resource Monitor {tag[1:]}\n\n{scope}\n\n{commits}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    validate(args.tag)
    if args.output:
        args.output.write_text(changelog(args.tag), encoding="utf-8")
    else:
        print(f"Validated {args.tag}")


if __name__ == "__main__":
    main()
