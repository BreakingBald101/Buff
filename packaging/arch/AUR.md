# Publishing Buff on the AUR

The AUR package is these three files: `PKGBUILD`, `buff.install` and `.SRCINFO`.
They are built and checked in a clean Arch container before each upload.

## First upload (once the AUR account exists)

1. SSH key for the AUR (once): `ssh-keygen -t ed25519 -f ~/.ssh/aur -C aur`, then paste
   `~/.ssh/aur.pub` into AUR → My Account → SSH Public Key. Add to `~/.ssh/config`:

       Host aur.archlinux.org
           IdentityFile ~/.ssh/aur
           User aur

2. Put the maintainer's AUR name in the first line of `PKGBUILD`.
3. Upload:

       git clone ssh://aur@aur.archlinux.org/buff.git aur-buff
       cp PKGBUILD buff.install .SRCINFO aur-buff/
       cd aur-buff && git add -A && git commit -m "Buff <version>" && git push

## Each release

1. Set `pkgver` (and `pkgrel=1`) in `PKGBUILD`.
2. Checksum of the release download:
   `curl -sL https://github.com/BreakingBald101/Buff/archive/refs/tags/v<version>.tar.gz | sha256sum`
3. Build, check and regenerate `.SRCINFO` in Arch (`makepkg`, `namcap`, `makepkg --printsrcinfo > .SRCINFO`).
4. Copy the three files into the AUR clone, commit and push.
