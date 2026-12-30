# Copyright (c) 2024, Neoservice and contributors
# For license information, please see license.txt

"""
Frappe Webmail Test Suite

Run tests with:
    bench --site [sitename] run-tests --app frappe_webmail
"""

import frappe


def one_of_erpnext(doctype, filters=None):
	"""The name of a record of ERPNext's (a company, a department) that a test uses, None where the site has none, or has
	no ERPNext: Frappe 16 raises on a table that is not there, where Frappe 15 answered None."""
	if not frappe.db.table_exists(doctype):
		return None
	return frappe.db.get_value(doctype, filters or {}, "name")
