"""Build the golden database: a complete fictional company inside Odoo.

    python -m understudy.seed install   # one time, slow: installs the Odoo modules into `base`
    python -m understudy.seed fill      # fast: clones `base` and adds the company -> `golden`
"""

from __future__ import annotations

import subprocess
import sys
from datetime import date

import psycopg2

from . import company as co
from . import services
from .client import LOGINS, Client

BASE = "base"
BUILD = "golden_build"
MODULES = "sale_management,sale_stock,purchase_stock,account"


def install() -> None:
    services.start_postgres()
    services.stop_odoo()
    services.write_odoo_conf()
    services.drop(BASE)
    with (services.RUNTIME / "install.log").open("wb") as log:
        subprocess.run(
            services.odoo_command("-c", str(services.ODOO_CONF), "-d", BASE, "-i", MODULES,
                                  "--stop-after-init", "--no-http"),
            env=services._env(), stdout=log, stderr=log, check=True,
        )


def _sql(database: str, statements: list[tuple[str, tuple]]) -> None:
    connection = psycopg2.connect(host="127.0.0.1", port=services.PG_PORT, user="odoo",
                                  password=services.passwords()["db"], dbname=database)
    with connection, connection.cursor() as cursor:
        for statement, values in statements:
            cursor.execute(statement, values)
    connection.close()


def _noon(day: date) -> str:
    return f"{day.isoformat()} 12:00:00"


def _set_admin_password(database: str) -> None:
    """Replace Odoo's default admin password before the database is ever used."""
    script = (
        f"env.ref('base.user_admin').write({{'login': 'admin', "
        f"'password': {services.passwords()['admin']!r}}})\n"
        "env['ir.config_parameter'].set_param('ir_attachment.location', 'db')\n"
        "env.cr.commit()\n"
    )
    subprocess.run(services.odoo_command("shell", "-c", str(services.ODOO_CONF), "-d", database,
                                         "--no-http"),
                   env=services._env(), input=script, text=True, capture_output=True, check=True)


def _setup_company(c: Client) -> None:
    eur = c.call("res.currency", "search", [["name", "=", "EUR"]],
                 context={"active_test": False})
    c.call("res.currency", "write", eur, {"active": True})
    c.call("res.company", "write", [1], {"name": co.COMPANY, "currency_id": eur[0]})
    # Prices are net and the company charges no tax, which keeps every amount easy to check.
    c.call("res.company", "write", [1], {"account_sale_tax_id": False,
                                         "account_purchase_tax_id": False})
    groups = [c.call("ir.model.data", "search_read", [["module", "=", m], ["name", "=", n]],
                     fields=["res_id"])[0]["res_id"]
              for m, n in (("sales_team", "group_sale_salesman_all_leads"),
                           ("stock", "group_stock_user"),
                           ("purchase", "group_purchase_user"),
                           ("account", "group_account_invoice"))]
    c.call("res.users", "create", {
        "name": "Understudy", "login": LOGINS["agent"], "email": LOGINS["agent"],
        "password": services.passwords()["agent"], "group_ids": [(4, g) for g in groups],
    }, context={"no_reset_password": True})


def _setup_catalogue(c: Client) -> dict[str, int]:
    names = sorted({s for p in co.PRODUCTS for s in p.suppliers})
    suppliers = {n: c.call("res.partner", "create", {
        "name": n, "is_company": True, "supplier_rank": 1,
        "email": f"orders@{n.lower().replace(' ', '')}.example"}) for n in names}
    warehouse = c.one("stock.warehouse", [], ["lot_stock_id"])
    location = warehouse["lot_stock_id"][0]
    categories = {flag: c.call("product.category", "create", {"name": name})
                  for flag, name in ((True, "Consumables"), (False, "Equipment"))}
    products = {}
    for p in co.PRODUCTS:
        products[p.sku] = c.call("product.product", "create", {
            "name": p.name, "default_code": p.sku, "list_price": p.price,
            "standard_price": p.cost, "type": "consu", "is_storable": True,
            "categ_id": categories[p.consumable], "taxes_id": [(5,)],
            "supplier_taxes_id": [(5,)], "invoice_policy": "order", "purchase_method": "purchase",
            # Odoo picks the first supplier in sequence order, so the preferred one comes first.
            "seller_ids": [(0, 0, {"partner_id": suppliers[s], "sequence": i + 1, "min_qty": 0,
                                   "price": p.cost - i}) for i, s in enumerate(p.suppliers)],
        })
        c.call("stock.warehouse.orderpoint", "create", {
            "product_id": products[p.sku], "location_id": location, "trigger": "manual",
            "product_min_qty": p.minimum, "product_max_qty": p.maximum})
        shipped = sum(q for o in co.ORDERS if o.delivered for s, q in o.lines if s == p.sku)
        quant = c.call("stock.quant", "create", {
            "product_id": products[p.sku], "location_id": location,
            "inventory_quantity": p.on_hand + shipped}, context={"inventory_mode": True})
        c.call("stock.quant", "action_apply_inventory", [quant])
    return products


def _create_order(c: Client, order: co.Order, partner: int, products: dict[str, int]) -> int:
    order_id = c.call("sale.order", "create", {
        "name": order.ref, "partner_id": partner,
        "order_line": [(0, 0, {"product_id": products[s], "product_uom_qty": q,
                               "price_unit": co.PRODUCT[s].price}) for s, q in order.lines]})
    c.call("sale.order", "action_confirm", [order_id])
    if order.promised:
        c.call("sale.order", "write", [order_id], {"commitment_date": _noon(order.promised)})
    return order_id


def _deliver(c: Client, order_id: int) -> None:
    picking = c.one("stock.picking", [["sale_id", "=", order_id]], ["id", "move_ids", "state"])
    if picking["state"] != "assigned":
        c.call("stock.picking", "action_assign", [picking["id"]])
    c.call("stock.move", "write", picking["move_ids"], {"picked": True})
    c.call("stock.picking", "button_validate", [picking["id"]])


def _invoice(c: Client, order: co.Order, order_id: int, products: dict[str, int]) -> None:
    context = {"active_model": "sale.order", "active_ids": [order_id], "active_id": order_id}
    wizard = c.call("sale.advance.payment.inv", "create",
                    {"advance_payment_method": "delivered"}, context=context)
    c.call("sale.advance.payment.inv", "create_invoices", [wizard], context=context)
    invoice = c.one("sale.order", [["id", "=", order_id]], ["invoice_ids"])["invoice_ids"][0]
    sku_of = {v: k for k, v in products.items()}
    for line in c.search_read("account.move.line", [["move_id", "=", invoice],
                                                    ["display_type", "=", "product"]],
                              ["product_id"]):
        sku = sku_of[line["product_id"][0]]
        if sku in order.billed:
            c.call("account.move.line", "write", [line["id"]], {"price_unit": order.billed[sku]})
    c.call("account.move", "write", [invoice],
           {"invoice_date": order.delivered.isoformat(), "name": order.invoice})
    c.call("account.move", "action_post", [invoice])


def _backdate(database: str) -> None:
    """Odoo stamps confirmations and deliveries with the real clock; use the company calendar."""
    statements = []
    for o in co.ORDERS:
        statements.append(("UPDATE sale_order SET date_order=%s WHERE name=%s",
                           (_noon(o.ordered), o.ref)))
        if o.delivered:
            done = _noon(o.delivered)
            statements += [
                ("UPDATE stock_picking SET date_done=%s, scheduled_date=%s WHERE origin=%s",
                 (done, done, o.ref)),
                ("UPDATE stock_move SET date=%s WHERE picking_id IN "
                 "(SELECT id FROM stock_picking WHERE origin=%s)", (done, o.ref)),
            ]
    _sql(database, statements)


def check(c: Client) -> None:
    """Fail loudly if Odoo's state does not match the company definition."""
    for p in co.PRODUCTS:
        row = c.one("product.product", [["default_code", "=", p.sku]],
                    ["qty_available", "free_qty"])
        expected = (p.on_hand, co.free_stock(p.sku))
        if (row["qty_available"], row["free_qty"]) != expected:
            raise AssertionError(f"{p.sku}: expected on hand/free {expected}, got {row}")
    for o in co.ORDERS:
        row = c.one("sale.order", [["name", "=", o.ref]], ["state", "delivery_status",
                                                           "invoice_ids"])
        if row["state"] != "sale" or (row["delivery_status"] == "full") != bool(o.delivered):
            raise AssertionError(f"{o.ref}: unexpected state {row}")
        if o.invoice:
            billed = sum(q * o.billed.get(s, co.PRODUCT[s].price) for s, q in o.lines)
            invoice = c.one("account.move", [["name", "=", o.invoice]], ["state", "amount_total"])
            if not invoice or (invoice["state"], invoice["amount_total"]) != ("posted", billed):
                raise AssertionError(f"{o.ref}: expected invoice of {billed}, got {invoice}")


def fill() -> None:
    services.start()
    services.clone(BUILD, BASE)
    _set_admin_password(BUILD)
    c = Client(BUILD)
    _setup_company(c)
    products = _setup_catalogue(c)
    partners = {n: c.call("res.partner", "create",
                          {"name": n, "email": e, "is_company": True, "customer_rank": 1})
                for n, e in co.CUSTOMERS.items()}
    for order in co.ORDERS:
        order_id = _create_order(c, order, partners[order.customer], products)
        if order.delivered:
            _deliver(c, order_id)
        if order.invoice:
            _invoice(c, order, order_id, products)
    _backdate(BUILD)
    check(c)
    services.drop(services.GOLDEN)
    services._admin_sql(services._disconnect(BUILD),
                        services.sql.SQL("ALTER DATABASE golden_build RENAME TO golden"))


if __name__ == "__main__":
    steps = {"install": install, "fill": fill}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    steps[sys.argv[1]]()
    print(f"{sys.argv[1]}: done")
