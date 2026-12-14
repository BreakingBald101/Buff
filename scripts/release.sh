#!/bin/bash
# Release Buff: every step of a release, in order, stopping at the first problem.
#
#   scripts/release.sh 0.13.7 notes.md            release 0.13.7 with these release notes
#   scripts/release.sh 0.13.7 notes.md --dry-run  everything local, in a throwaway copy;
#                                                 nothing is committed, pushed or published
#
# 1. checks: on main, nothing uncommitted, up to date with GitHub, the tag is new
# 2. tests, pyflakes, the app smoke test, shell syntax
# 3. the version in all six places (Arch checksum SKIP until the tag exists), a Fedora
#    changelog entry, and the packaging test
# 4. asks, then commits and pushes main, and WAITS FOR CI: a failure stops it here,
#    before anything is tagged or published
# 5. tags, builds the download (buff-VERSION.tar.gz, unpacking to Buff-VERSION/, the
#    names the updater and get-buff.sh look for) and publishes the GitHub release
# 6. puts GitHub's own tag archive checksum in the Arch package, commits and pushes
# 7. checks the release as the updater will see it
#
# The AUR and Copr are published separately (they need their own logins).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:-}"
NOTES="${2:-}"
DRY=false
[[ "${3:-}" == "--dry-run" ]] && DRY=true
REPO=BreakingBald101/Buff
PY="$PWD/.venv/bin/python"
[[ -x $PY ]] || PY=$(command -v python3)

die() { echo "release: $*" >&2; exit 1; }
step() { echo; echo "== $*"; }

[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "usage: scripts/release.sh X.Y.Z notes.md [--dry-run]"
[[ -s "$NOTES" ]] || die "release notes file '$NOTES' is missing or empty"
NOTES=$(realpath "$NOTES")
TAG="v$VERSION"

step "1. Checks"
command -v gh >/dev/null || die "needs gh (GitHub's command-line tool)"
if ! $DRY; then
    [[ "$(git branch --show-current)" == main ]] || die "not on main"
    [[ -z "$(git status --porcelain)" ]] || die "uncommitted changes: commit or stash them first"
    git fetch -q origin
    [[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] || die "main isn't the same as GitHub's: pull or push first"
fi
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null && die "tag $TAG already exists"
OLD=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' buff/__init__.py)
[[ "$(printf '%s\n%s\n' "$OLD" "$VERSION" | sort -V | tail -1)" == "$VERSION" && "$OLD" != "$VERSION" ]] \
    || die "$VERSION isn't newer than $OLD"
echo "$OLD -> $VERSION"

step "2. Tests"
$PY -m pytest -q
$PY -m pyflakes buff tests
QT_QPA_PLATFORM=offscreen $PY tests/app_smoke.py
for f in install.sh uninstall.sh get-buff.sh packaging/files/buff-tray scripts/*.sh; do bash -n "$f"; done

WORK=.
if $DRY; then
    WORK=$(mktemp -d)
    trap 'git worktree remove --force "$WORK" >/dev/null 2>&1 || true' EXIT
    git worktree add -q --detach "$WORK" HEAD
    git diff HEAD | (cd "$WORK" && git apply --allow-empty)  # with any uncommitted changes
fi

step "3. Version $VERSION"
(
cd "$WORK"
sed -i "s/^version = \".*\"/version = \"$VERSION\"/" pyproject.toml
sed -i "s/^__version__ = \".*\"/__version__ = \"$VERSION\"/" buff/__init__.py
sed -i -e "s/^pkgver=.*/pkgver=$VERSION/" -e "s/^pkgrel=.*/pkgrel=1/" \
       -e "s/^sha256sums=.*/sha256sums=('SKIP')/" packaging/arch/PKGBUILD
sed -i -e "s/^\tpkgver = .*/\tpkgver = $VERSION/" -e "s/^\tpkgrel = .*/\tpkgrel = 1/" \
       -e "s/$OLD/$VERSION/g" -e "s/^\tsha256sums = .*/\tsha256sums = SKIP/" packaging/arch/.SRCINFO
sed -i "s/^Version:\( *\).*/Version:\1$VERSION/" packaging/fedora/buff.spec
entry="* $(LC_ALL=C date '+%a %b %d %Y') Buff contributors - $VERSION-1\n- See https://github.com/$REPO/releases/tag/$TAG\n"
sed -i "s|^%changelog\$|%changelog\n$entry|" packaging/fedora/buff.spec
"$PY" -m pytest -q tests/test_packaging.py
git --no-pager diff --stat
)

if $DRY; then
    step "Dry run: all local steps passed. Nothing was committed, pushed or published."
    exit 0
fi

read -r -p "Publish Buff $VERSION on GitHub? This is public. [y/N] " ok
[[ "$ok" == [yY] ]] || die "stopped; the version changes are left uncommitted"

step "4. Commit, push, wait for CI"
git add pyproject.toml buff/__init__.py packaging/arch/PKGBUILD packaging/arch/.SRCINFO packaging/fedora/buff.spec
git commit -q -m "Buff $VERSION"
git push -q origin main
SHA=$(git rev-parse HEAD)
echo "waiting for CI on ${SHA:0:7}..."
RUN=""
for _ in $(seq 60); do
    RUN=$(gh run list -R $REPO --commit "$SHA" --json databaseId -q '.[0].databaseId' 2>/dev/null || true)
    [[ -n "$RUN" ]] && break
    sleep 5
done
[[ -n "$RUN" ]] || die "CI didn't start; nothing is tagged. Look at GitHub Actions"
gh run watch -R $REPO "$RUN" --exit-status >/dev/null \
    || die "CI failed (gh run view $RUN --log-failed). Nothing is tagged or published; fix it and run again with the next version"
echo "CI passed"

step "5. Tag and publish"
git tag -a "$TAG" -m "Buff $VERSION"
git push -q origin "$TAG"
OUT=$(mktemp -d)
git archive --prefix="Buff-$VERSION/" -o "$OUT/buff-$VERSION.tar.gz" "$TAG"
tar -xzOf "$OUT/buff-$VERSION.tar.gz" "Buff-$VERSION/buff/__init__.py" | grep -q "\"$VERSION\"" \
    || die "the download doesn't say $VERSION"
gh release create "$TAG" "$OUT/buff-$VERSION.tar.gz" -R $REPO --title "Buff $VERSION" \
    --notes-file "$NOTES" --verify-tag

step "6. Arch checksum"
curl -fsSL -o "$OUT/tag.tar.gz" "https://github.com/$REPO/archive/refs/tags/$TAG.tar.gz"
SUM=$(sha256sum "$OUT/tag.tar.gz" | cut -d' ' -f1)
sed -i "s/^sha256sums=.*/sha256sums=('$SUM')/" packaging/arch/PKGBUILD
sed -i "s/^\tsha256sums = .*/\tsha256sums = $SUM/" packaging/arch/.SRCINFO
$PY -m pytest -q tests/test_packaging.py
git add packaging/arch/PKGBUILD packaging/arch/.SRCINFO
git commit -q -m "AUR package: $VERSION"
git push -q origin main

step "7. As the updater sees it"
gh release view "$TAG" -R $REPO --json assets,isDraft,isPrerelease \
    -q '"assets: \([.assets[].name] | join(", ")); draft: \(.isDraft); prerelease: \(.isPrerelease)"'
gh release view "$TAG" -R $REPO --json assets -q '.assets[].name' | grep -qx "buff-$VERSION.tar.gz" \
    || die "the release has no buff-$VERSION.tar.gz"
rm -rf "$OUT"
echo
echo "Buff $VERSION is out: https://github.com/$REPO/releases/tag/$TAG"
echo "Still to do by hand: the AUR (packaging/arch) and Copr."
