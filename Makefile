PYTHON ?= python3

.PHONY: generate verify selftest

generate:
	$(PYTHON) automation/scripts/generate.py

verify:
	$(PYTHON) automation/scripts/verify.py

selftest:
	$(PYTHON) automation/scripts/verify.py --self-test
