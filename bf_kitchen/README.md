# Symbifox: kitchen (`bf_kitchen`)

Recipes and plate cost for restaurants, caterers and kitchens, built on Odoo's stock,
purchase and kits: recipes and plate cost, the kitchen stock (counts, losses, preparations
made ahead), and what the kitchen consumed between two counts against what it sold (the
theoretical/actual variance), the orders to suppliers, and menu engineering.

## Features

- **Recipes on kits.** A dish is a bill of materials of type kit: when it leaves the stock,
  at the register or at delivery, Odoo explodes it into its ingredients. Nothing is
  rewritten.
- **Net, yield, gross.** Each recipe line holds the net quantity on the plate and the yield
  (45 % for a whole salmon). The gross quantity, the one that leaves the stock, follows. The
  yield is copied from the ingredient when the line is created, then kept.
- **Sub-recipes.** A stock, a sauce, a dough is a preparation used in other recipes; its cost
  follows its own ingredients. Saving a recipe refreshes its cost and the cost of every
  recipe that uses it; a preparation or a dish without an active recipe costs 0.
- **Ingredient cost from the last bill.** The cost of one stock unit comes from the last
  validated vendor bill by bill date (a late-entered older bill does not replace a newer
  price), net of discount and taxes, in the company currency, brought back to the stock
  unit. A bill put back to draft, cancelled or fully reversed by posted credit notes
  (reconciled or not) falls back to the previous one; a partial credit note keeps its price. Costs are kept per company and per variant. An entered cost serves until
  the first bill (typing the kitchen cost of an ingredient with no bill enters it). A nightly
  job recomputes every ingredient from its bills and every preparation and dish from its
  recipe.
- **Never blocks a validation.** A bill line whose unit cannot be brought back to the stock
  unit goes to **Costs to check**; the computation runs in a savepoint.
- **Plate cost, food cost, suggested price.** Per recipe: plate cost, food cost ratio, target
  (30 % by default), suggested price with the company's rounding (0.05, 0.25, dollar, .95),
  margin, and a flag when an ingredient cost is older than 60 days.
- **Alert.** When a bill pushes a dish over its target (or further over it), the kitchen
  manager gets one activity, with the ingredients and the bill. The activity carries no
  figure (anyone who reads the product reads it): the figures are on the recipe.
- **Lines to attach.** Bill lines with no product, from suppliers marked "food supplier",
  are attached once to an ingredient with their format (a case of 12 x 1 L). The posted
  line itself is not rewritten. The vendor line created on the ingredient (code, name,
  format and its billed unit, price per purchase unit in the bill currency) makes the next
  bill, typed or read by OCR, carry the product. The format applies only to the lines in its
  billed unit: a line of the same vendor in g is read in g.
- **Received.** A button on a draft vendor bill without a purchase order brings the
  ingredients into stock on the day they arrive, once per line, valued at the bill line's
  cost to the fraction of a cent (in perpetual valuation, the stock interim account is
  settled by the bill). Only lines with a product: a line without one is booked to an
  expense account; on a draft bill, set the ingredient as its product first. Cancelling the
  bill sends back what is still in, up to what is on hand in the receipt's location (a
  return already made from Inventory is deducted; what was already used stays, is noted on
  the bill, and keeps the line counted as received). A line sent back in full can be
  received again. A received line keeps its product, unit and quantity, and a received bill
  or line cannot be deleted while the goods are in.
- **Allergens.** Declared on the ingredient (Health Canada's priority list, from
  `bf_food_allergen`), carried up to preparations and dishes, plus "may contain".
- **Printouts.** Technical sheet with or without costs; allergen sheet of the menu.
- **Kitchen locations.** Walk-in cooler, freezer, dry storage and bar under the stock of the
  warehouse, made for the companies that cook (or from the settings), in the order a cook
  walks through them. Each item can say where it is stored.
- **Counts.** A count walks through every location of the warehouse, the stock location
  last: sales, receipts, losses and preparations move the stock there, and it can be
  negative. Each location is applied as soon as it is entered (a count applied hours later
  would put back what was sold in between). Whole purchase units plus what is left of an
  opened one; "None here" counts 0; an item not entered keeps its stock. The variance is
  kept, valued at kitchen cost. Before counting, the screen warns of transfers not validated
  and register orders still open. A weekly, biweekly or monthly reminder prepares the next
  count for the kitchen manager. Items tracked by lot are left to the Inventory app.
- **Losses.** What, how much, why, in a few taps on a phone: a scrap is recorded and
  validated at once, even when Odoo's figures say there is not that much (a loss is a fact).
  A dish lost leaves the stock as its ingredients. Six reasons are shipped (expired, cooking
  failure, customer return, spilled or dropped, staff meal, tasting). Each loss carries its
  value at kitchen cost, for the kitchen manager.
- **Preparations made ahead.** A preparation can be held in stock (a stock, a sauce): the
  dishes then take it from the stock, and "I prepared" records a batch, its ingredients out
  and the preparation in, in one tap. At standard cost, Odoo's default, a batch enters at the
  preparation's inventory cost (0 until someone sets it) while its ingredients leave at their
  value: put the preparations held in stock in a product category at average cost (AVCO) or
  FIFO, where a batch enters at the value of its ingredients. Making it on the
  fly again is refused while some of it is in stock or a batch is in progress, and either
  switch waits for the deliveries and register orders already under way.
- **Sales from every source.** What leaves without a delivery (an invoice with no sales order,
  the school meals served, the sales of another register) leaves through one **Kitchen
  consumption** transfer of the warehouse, so that Odoo explodes the dishes into their
  ingredients; what is not in stock goes negative, as at the register. The sources are
  bridges: `bf_kitchen_pos` (Odoo's register), `bf_kitchen_sale` (sales orders and invoices),
  `bf_kitchen_school_meal` (school meals), `bf_kitchen_sales_import` (another register).
- **Variance between two counts.** Since every sale has already taken its ingredients out,
  what a count adjusts is what the sales do not explain. Between two finished counts (from the
  moment the stock location of each was applied), per item: bought, consumed by sales (by
  source), lost (by reason), used in and made by the kitchen, and the unexplained variance,
  in quantity and at today's kitchen cost; the ten biggest variances, the variance as a share
  of purchases, and an analysis by item. The report warns of a consumption recorded after the
  first count for a day before it (that count already saw the food gone). The stock location
  is applied last and closes the count: no other location is applied after it. From a finished
  count, one button gives the variance since the previous one. Kitchen manager only.
- **Orders to suppliers.** Min and max per item on Odoo's own reordering rules (Kitchen >
  Purchasing > Stock levels), the delivery days of each food supplier and how many days ahead
  it must be ordered. The **order guide** of a supplier gives, for its next delivery, each item
  it sells: on hand, Odoo's forecast until the delivery after (stock, receipts and deliveries
  under way), the known demand Odoo does not count yet (the school meals ordered, with
  `bf_kitchen_school_meal`), the min and max, and a suggested quantity in the supplier's unit
  (below the min, up to the max; at least the supplier's minimum). One button makes Odoo's
  request for quotation for the delivery date, with the user's own Purchase rights.
- **Menu engineering.** For a period (Kitchen > Reports > Menu engineering), each dish of the
  menu by popularity and margin, within its section (its register category with `bf_kitchen_pos`,
  otherwise its product category: a dessert is compared with the desserts). Popular: it sells at least 70 % of an even share of its section's
  portions; profitable: its margin per portion (the price really obtained, less today's plate
  cost) reaches the section's average margin, weighted by what sold. **Star**, **plowhorse**
  (popular, thin margin), **puzzle** (good margin, few sold) or **dog**, each with its advice,
  in a list, a board by quadrant and a pivot. The sales come from every source the bridges know
  (register, invoices, another register, school meals); sales imported without amounts count at
  the dish's selling price, said estimated. A dish for sale that sold nothing is on the matrix too;
  a dish sold without a recipe is shown, not classified, and its sales are kept out of the food cost
  and the margin (said apart). The period is in the restaurant's time zone
  (the company's), whoever looks. A plain credit note lowers the sales, not the portions served;
  one that cancels the invoice takes its portions back.
- **Food cost of the period.** The variance report also gives the food sales of the period, the
  theoretical food cost (what the recipes say the sales consumed) and the actual food cost (what
  left the stock: consumed, lost and unexplained), each as a share of the sales that left from that
  warehouse (dishes, and items sold as they are). An invoice without a sales order, a school meal and
  an imported day count when their food left the stock, as the stock moves are read; a sales order's
  invoice and a credit note by their day.
- **If an ingredient goes up.** Choose ingredients (or preparations) and a percentage (Kitchen >
  Reports > If an ingredient goes up): every dish that uses them, through its preparations and
  the dishes of a set menu, with its plate cost and food cost now and after, the ones that go over
  their target, and the price that brings those back to it.

## Units

Stock each ingredient in its smallest kitchen unit (g, ml, unit). Odoo rounds a kit line up
to its unit, then converts to the stock unit: 3 g of salt stocked in kg becomes 0.00 kg.
What is refused: in a preparation, a line whose quantity becomes 0 in the stock unit; in a
dish, an ingredient whose quantity for one portion, sub-recipes exploded as Odoo does at the
sale, becomes 0. A dish is checked again when its number of portions or unit changes, and
when a preparation it uses changes.
A purchase unit such as "bunch (60 g)" can be created in the Weight category.

## Rights

- **Cook**: reads recipes without their costs, counts the stock, declares losses and records
  the batches of preparations made ahead. Implies Inventory / User.
- **Kitchen manager**: writes recipes and kitchen products through the module's own access
  rights, without any Manufacturing group. That write is limited to kitchen products and
  recipes; a user who can already write products through another group (stock, purchase,
  sales, accounting, manufacturing manager) keeps that access whole. Within that limit, the
  vendor lines of kitchen products are writable too, and the fields that settle accounting
  and valuation are not: taxes, accounts and other properties, cost, category, company, type.
- The kitchen manager sets the min and max of kitchen items on Odoo's reordering rules, and
  reads the order guide; making its request for quotation takes Purchase / User as well. Only
  manual rules are the kitchen's; an automatic rule stays the stock manager's. Odoo's own
  Replenish button on a product form remains an Inventory right: it makes a draft request for
  quotation, never sent.
- Lines to attach and costs to check need Accounting / Billing as well, and so do attaching
  and ignoring a line. Only a kitchen ingredient can be attached. The kitchen fields of a
  bill line (ingredient, format, receipt, cost issue), the link between a receipt and its bill
  line, the kitchen type of a recipe and the computed costs are written by the module's own
  buttons and engine only, never directly. The technical sheet with costs is refused to anyone but the kitchen
  manager, also at its report address.
- Odoo itself lets every internal user read the product cost (`standard_price`) and the
  vendor prices (`product.supplierinfo.price`). The module hides its own costs from the
  cook, not those native fields.

## What the module does not do yet

The stock valuation stays Odoo's: the module never writes the product cost. The variance is
valued at today's kitchen cost, not at the cost of each day. The order guide does not send the
order: the request for quotation is Odoo's, sent from Purchase. Menu engineering values at today's
plate cost; a sales order delivered but not invoiced yet is not in its sales. The kitchen locations list is the Inventory administrator's (writing a location is
theirs in Odoo).

## Requirements

Odoo 18 with Inventory with stock valuation (`stock_account`), Purchase (`purchase_stock`)
and Manufacturing (`mrp`, for the kits), and `bf_food_allergen` for the list of
allergens. The interface is in English with a French (Canada) translation.

## Changelog

- 18.0.1.0.0: first release, recipes and plate cost.
- 18.0.1.0.1: the recipe title takes the full width of the form (a long dish name was cut).
- 18.0.1.0.2: the Attach wizard has its title. The printed sheets
  carry the company of the recipe and print their numbers in the reader's language (120, 2,5,
  33,4 %), with the allergen marks centred under their heading. The preparation list and form
  no longer show the columns of a dish. The recipe lines have short headings that fit. The
  ingredient cost reads per kg or per L with its currency (27.50 $ / kg), and the entered cost
  is hidden once a bill gives the cost. A vendor format is above 0, or empty. The plate cost
  activity is written in the language of the manager who receives it. New app icon (a chef's
  toque).
- 18.0.1.0.3: a preparation's cost per unit made reads per kg or per L (0.84 $ / L, not 0.00 $), and
  the preparation list headings fit. The ingredient and preparation forms show their readable
  cost in one piece (27.50 $ / kg).
- 18.0.1.1.0: the kitchen stock. Kitchen locations, counts walked location by location and
  applied as they are entered, losses in a few taps (a dish lost leaves as its ingredients),
  preparations held in stock with "I prepared", a count reminder.
- 18.0.1.2.0: sales and the theoretical/actual variance. The Kitchen consumption operation type
  for what leaves without a delivery, the variance report between two counts. The kitchen
  installs on a database without French (the loss reasons were searched in French). The
  notes the kitchen leaves on a bill or a transfer no longer need the user to have an email
  address ("Received" failed without one). A kitchen warehouse per company (settings): where the
  sales with no delivery of their own leave from, and where Received brings the ingredients (the
  first warehouse when none is set). The stock location closes a count: no location is applied
  after it.
- 18.0.1.3.0: orders to suppliers. Min and max on Odoo's reordering rules for the kitchen
  manager (kitchen items only), delivery days and order lead of food suppliers, the order guide
  per supplier and its request for quotation. An allergen still declared by a kitchen item is
  neither archived nor deleted. French translation completed.
- 18.0.1.4.0: menu engineering (popularity and margin by section, from the sales of every source),
  the food cost of the period in the variance report (theoretical and actual, as a share of the food
  sales), and the effect of an ingredient price increase on the dishes.
- 18.0.1.4.1: Each wizard is readable by its author only (see « Wizards are owner-scoped »).
- 18.0.1.4.2: Code style only (an identity test written `is not`); no change in behaviour.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.kitchen.attach.line`
- `bf.kitchen.loss`
- `bf.kitchen.prepared`
- `bf.kitchen.variance`
- `bf.kitchen.variance.line`
- `bf.kitchen.menu`
- `bf.kitchen.menu.line`
- `bf.kitchen.price.impact`
- `bf.kitchen.price.impact.line`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Licence

Business Source License 1.1 (see `LICENSE`). Each version converts to LGPL-3 on
its Change Date: 2030-11-30 for this one. In the meantime, use in production for
your own internal business operations is permitted.
