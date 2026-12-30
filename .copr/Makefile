# COPR "make srpm" entry point, so builds come straight from the tagged checkout.
srpm:
	dnf -y install git-core rpm-build
	git config --global --add safe.directory "$(CURDIR)"
	version=$$(rpmspec -q --srpm --qf "%{version}" quickpeek.spec) && git archive --prefix=quickpeek-$$version/ -o quickpeek-$$version.tar.gz HEAD
	rpmbuild -bs quickpeek.spec --define "_sourcedir $(CURDIR)" --define "_srcrpmdir $(outdir)"
