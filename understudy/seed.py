"""Build the golden database: a complete fictional company inside Odoo.

    python -m understudy.seed install   # one time, slow: installs the Odoo modules into `base`
    python -m understudy.seed fill      # fast: clones `base` and adds the company -> `golden`
    python -m understudy.seed fill-hard # the larger company -> `golden_hard`
"""

from __future__ import annotations

import subprocess
import sys
from collections import Counter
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
    _set_admin_password(BASE)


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


def _setup_catalogue(c: Client, world: co.World) -> dict[str, int]:
    names = sorted({s for p in world.products for s in p.suppliers})
    suppliers = dict(zip(names, c.call("res.partner", "create", [{
        "name": n, "is_company": True, "supplier_rank": 1,
        "email": f"orders@{n.lower().replace(' ', '')}.example"} for n in names])))
    location = c.one("stock.warehouse", [], ["lot_stock_id"])["lot_stock_id"][0]
    categories = {flag: c.call("product.category", "create", {"name": name})
                  for flag, name in ((True, "Consumables"), (False, "Equipment"))}
    ids = c.call("product.product", "create", [{
        "name": p.name, "default_code": p.sku, "list_price": p.price,
        "standard_price": p.cost, "type": "consu", "is_storable": True,
        "categ_id": categories[p.consumable], "taxes_id": [(5,)],
        "supplier_taxes_id": [(5,)], "invoice_policy": "order", "purchase_method": "purchase",
        # Odoo picks the first supplier in sequence order, so the preferred one comes first.
        "seller_ids": [(0, 0, {"partner_id": suppliers[s], "sequence": i + 1, "min_qty": 0,
                               "price": p.cost - i}) for i, s in enumerate(p.suppliers)],
    } for p in world.products])
    products = {p.sku: id_ for p, id_ in zip(world.products, ids)}
    c.call("stock.warehouse.orderpoint", "create", [{
        "product_id": products[p.sku], "location_id": location, "trigger": "manual",
        "product_min_qty": p.minimum, "product_max_qty": p.maximum} for p in world.products])
    shipped = Counter()
    for order in world.orders:
        if order.delivered:
            shipped.update(dict(order.lines))
    quants = c.call("stock.quant", "create", [{
        "product_id": products[p.sku], "location_id": location,
        "inventory_quantity": p.on_hand + shipped[p.sku]} for p in world.products],
        context={"inventory_mode": True})
    c.call("stock.quant", "action_apply_inventory", quants)
    return products


def _create_orders(c: Client, orders: list[co.Order], world: co.World, partners: dict[str, int],
                   products: dict[str, int]) -> None:
    ids = c.call("sale.order", "create", [{
        "name": o.ref, "partner_id": partners[o.customer],
        # Must be known before confirming: Odoo copies it to the delivery as a deadline, and later
        # quantity changes only merge into a delivery with the same deadline.
        "commitment_date": _noon(o.promised) if o.promised else False,
        "order_line": [(0, 0, {"product_id": products[s], "product_uom_qty": q,
                               "price_unit": world.product[s].price}) for s, q in o.lines],
    } for o in orders])
    c.call("sale.order", "action_confirm", ids)
    shipped = [id_ for o, id_ in zip(orders, ids) if o.delivered]
    if shipped:
        _deliver(c, shipped)
        _invoice(c, [o for o in orders if o.delivered], shipped, products)


def _deliver(c: Client, order_ids: list[int]) -> None:
    pickings = c.search_read("stock.picking", [["sale_id", "in", order_ids]], ["move_ids"])
    ids = [p["id"] for p in pickings]
    c.call("stock.picking", "action_assign", ids)
    c.call("stock.move", "write", [m for p in pickings for m in p["move_ids"]], {"picked": True})
    c.call("stock.picking", "button_validate", ids)


def _invoice(c: Client, orders: list[co.Order], order_ids: list[int],
             products: dict[str, int]) -> None:
    context = {"active_model": "sale.order", "active_ids": order_ids, "active_id": order_ids[0]}
    wizard = c.call("sale.advance.payment.inv", "create",
                    {"advance_payment_method": "delivered", "consolidated_billing": False},
                    context=context)
    c.call("sale.advance.payment.inv", "create_invoices", [wizard], context=context)
    invoice_of = {r["id"]: r["invoice_ids"] for r in c.search_read(
        "sale.order", [["id", "in", order_ids]], ["invoice_ids"])}
    for order, order_id in zip(orders, order_ids):
        [invoice] = invoice_of[order_id]
        for sku, price in order.billed.items():
            line = c.one("account.move.line", [["move_id", "=", invoice],
                                               ["product_id", "=", products[sku]]], ["id"])
            c.call("account.move.line", "write", [line["id"]], {"price_unit": price})
        c.call("account.move", "write", [invoice],
               {"invoice_date": order.delivered.isoformat(), "name": order.invoice})
    c.call("account.move", "action_post", [i for ids in invoice_of.values() for i in ids])


def _backdate(database: str, world: co.World) -> None:
    """Odoo stamps everything with the real clock; use the company calendar instead."""
    statements = []
    for o in world.orders:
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


def check(c: Client, world: co.World) -> None:
    """Fail loudly if Odoo's state does not match the company definition."""
    stock = {r["default_code"]: (r["qty_available"], r["free_qty"]) for r in c.search_read(
        "product.product", [["default_code", "!=", False]],
        ["default_code", "qty_available", "free_qty"])}
    for p in world.products:
        expected = (p.on_hand, world.free_stock(p.sku))
        if stock[p.sku] != expected:
            raise AssertionError(f"{p.sku}: expected on hand/free {expected}, got {stock[p.sku]}")
    rows = {r["name"]: r for r in c.search_read("sale.order", [], ["name", "state",
                                                                  "delivery_status"])}
    invoices = {r["name"]: (r["state"], r["amount_total"], r["invoice_origin"])
                for r in c.search_read("account.move", [["move_type", "=", "out_invoice"]],
                                       ["name", "state", "amount_total", "invoice_origin"])}
    for o in world.orders:
        row = rows[o.ref]
        if row["state"] != "sale" or (row["delivery_status"] == "full") != bool(o.delivered):
            raise AssertionError(f"{o.ref}: unexpected state {row}")
        if o.invoice:
            billed = sum(q * o.billed.get(s, world.product[s].price) for s, q in o.lines)
            if invoices.get(o.invoice) != ("posted", billed, o.ref):
                raise AssertionError(f"{o.ref}: expected invoice of {billed}, "
                                     f"got {invoices.get(o.invoice)}")


def fill(world: co.World = co.CORE, name: str = services.GOLDEN) -> None:
    services.start()
    services.clone(BUILD, BASE)
    c = Client(BUILD)
    _setup_company(c)
    products = _setup_catalogue(c, world)
    partners = dict(zip(world.customers, c.call("res.partner", "create", [
        {"name": n, "email": e, "is_company": True, "customer_rank": 1}
        for n, e in world.customers.items()])))
    for start in range(0, len(world.orders), 20):
        _create_orders(c, list(world.orders[start:start + 20]), world, partners, products)
        print(f"  {min(start + 20, len(world.orders))}/{len(world.orders)} orders", flush=True)
    _backdate(BUILD, world)
    check(c, world)
    services.drop(name)
    services._admin_sql(services._disconnect(BUILD),
                        services.sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
                            services.sql.Identifier(BUILD), services.sql.Identifier(name)))


def fill_hard() -> None:
    from .hard import build  # generated on demand
    fill(build()[0], services.GOLDEN_HARD)


if __name__ == "__main__":
    steps = {"install": install, "fill": fill, "fill-hard": fill_hard}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    steps[sys.argv[1]]()
    print(f"{sys.argv[1]}: done")
