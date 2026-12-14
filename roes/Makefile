PYTHON ?= /opt/homebrew/bin/python3.12
ifeq ($(wildcard $(PYTHON)),)
PYTHON := python3
endif

.PHONY: setup build test package publish-pack install rollback

setup:
	$(PYTHON) tools/setup_deps.py setup

build:
	$(PYTHON) tools/setup_deps.py build
	$(PYTHON) tools/build_cdb.py

test:
	$(PYTHON) -m unittest discover -s tests -p "test_*.py" -v

package: build
	$(PYTHON) tools/package_expansion.py

publish-pack: build
	$(PYTHON) tools/pack_publish.py

install:
	$(PYTHON) tools/install_expansion.py install

rollback:
	$(PYTHON) tools/install_expansion.py rollback
