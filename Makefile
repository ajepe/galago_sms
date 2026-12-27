.PHONY: odoo-test odoo-package

odoo-test: ## Run the Odoo 20 add-on test suite in Docker
	./scripts/odoo20_test.sh

odoo-package: ## Build dist/galago_sms-<version>.zip
	./scripts/package_odoo_addon.sh
