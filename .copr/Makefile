# Copr builds Buff's Fedora package from this repository ("make_srpm" method):
# it downloads the release named in the spec and makes the source package.
spec = packaging/fedora/buff.spec

srpm:
	dnf -y install rpmdevtools rpm-build
	spectool -g -C $(outdir) $(spec)
	rpmbuild -bs --define "_sourcedir $(outdir)" --define "_srcrpmdir $(outdir)" $(spec)
