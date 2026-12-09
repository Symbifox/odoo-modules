import { beforeEach, describe, expect, test } from "@odoo/hoot";
import { queryOne } from "@odoo/hoot-dom";
import { animationFrame } from "@odoo/hoot-mock";
import {
    contains,
    defineActions,
    defineMenus,
    defineModels,
    fields,
    getService,
    models,
    mountWithCleanup,
    onRpc,
    patchWithCleanup,
} from "@web/../tests/web_test_helpers";

import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { SelectCreateDialog } from "@web/views/view_dialogs/select_create_dialog";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";
import { ListRenderer } from "@web/views/list/list_renderer";
import { router } from "@web/core/browser/router";
import { redirect } from "@web/core/utils/urls";
import { WebClient } from "@web/webclient/webclient";
import { urlDeLAction, urlDeLaFiche } from "@bf_list_open_new_tab/list_renderer_patch";

describe.current.tags("desktop");

defineActions([
    {
        id: 3,
        xml_id: "action_3",
        name: "Partenaires",
        res_model: "partner",
        views: [
            [false, "list"],
            [false, "form"],
        ],
    },
    {
        id: 5,
        xml_id: "action_5",
        name: "Partenaires modifiables",
        res_model: "partner",
        views: [
            [5, "list"],
            [false, "form"],
        ],
    },
    {
        id: 7,
        xml_id: "action_7",
        name: "Partenaires en édition multiple",
        res_model: "partner",
        views: [
            [7, "list"],
            [false, "form"],
        ],
    },
    {
        id: 6,
        xml_id: "action_6",
        name: "Partenaires sans ouverture",
        res_model: "partner",
        views: [
            [6, "list"],
            [false, "form"],
        ],
    },
]);

defineActions([
    {
        id: 8,
        xml_id: "action_8",
        name: "Partenaires sans formulaire",
        res_model: "partner",
        views: [[false, "list"]],
    },
    {
        id: 10,
        xml_id: "action_10",
        name: "Partenaires à rendu surchargé",
        res_model: "partner",
        views: [
            [10, "list"],
            [false, "form"],
        ],
    },
    {
        id: 9,
        xml_id: "action_9",
        name: "Partenaires à clic surchargé",
        res_model: "partner",
        views: [
            [9, "list"],
            [false, "form"],
        ],
    },
]);

let surcharges;

class ListeSurchargee extends ListController {
    async openRecord(record) {
        surcharges.push(record.resId);
    }
}

registry.category("views").add("bf_liste_surchargee", { ...listView, Controller: ListeSurchargee });

class RenduSurcharge extends ListRenderer {
    async onCellClicked(record) {
        surcharges.push(-record.resId);
    }
}

registry.category("views").add("bf_rendu_surcharge", { ...listView, Renderer: RenduSurcharge });

defineMenus([{ id: 0 }]);

class Partner extends models.Model {
    name = fields.Char();
    parent_id = fields.Many2one({ relation: "partner" });
    child_ids = fields.One2many({ relation: "partner", relation_field: "parent_id" });

    _records = [
        { id: 1, name: "Premier", child_ids: [2] },
        { id: 2, name: "Deuxième", parent_id: 1 },
        { id: 3, name: "Troisième" },
    ];
    _views = {
        list: `<list><field name="name"/></list>`,
        "list,5": `<list editable="bottom"><field name="name"/></list>`,
        "list,6": `<list no_open="1"><field name="name"/></list>`,
        "list,7": `<list multi_edit="1"><field name="name"/></list>`,
        "list,9": `<list js_class="bf_liste_surchargee"><field name="name"/></list>`,
        "list,10": `<list js_class="bf_rendu_surcharge"><field name="name"/></list>`,
        "list,21": `<list action="methode_qui_ecrit" type="object"><field name="name"/></list>`,
        form: `
            <form>
                <field name="name"/>
                <field name="child_ids">
                    <list><field name="name"/></list>
                </field>
            </form>`,
        search: `<search/>`,
    };
}

class MailActivity extends models.Model {
    _name = "mail.activity";
    summary = fields.Char();
    _records = [
        { id: 11, summary: "Rappeler" },
        { id: 12, summary: "Relancer" },
        { id: 13, summary: "Sans accès" },
    ];
    _views = {
        list: `<list action="action_open_document" type="object"><field name="summary"/></list>`,
        search: `<search/>`,
    };
}

defineModels([Partner, MailActivity]);

defineActions([
    {
        id: 20,
        xml_id: "action_20",
        name: "Mes activités",
        res_model: "mail.activity",
        views: [[false, "list"]],
    },
    {
        id: 21,
        xml_id: "action_21",
        name: "Partenaires à méthode inconnue",
        res_model: "partner",
        views: [
            [21, "list"],
            [false, "form"],
        ],
    },
]);

let appels;

onRpc("mail.activity", "action_open_document", ({ args }) => {
    appels.push(args[0]);
    const [id] = args[0];
    if (id === 13) {
        return { type: "ir.actions.act_window", res_model: "partner", target: "new", res_id: 3 };
    }
    return {
        type: "ir.actions.act_window",
        res_model: "partner",
        res_id: id === 11 ? 1 : 2,
        target: "current",
        view_mode: "form",
    };
});

onRpc("partner", "methode_qui_ecrit", ({ args }) => {
    appels.push(["ecrit", ...args[0]]);
    return false;
});

onRpc("has_group", () => true);

let ouvertures;

beforeEach(() => {
    ouvertures = [];
    surcharges = [];
    appels = [];
    patchWithCleanup(browser.location, { origin: "http://example.com" });
    patchWithCleanup(browser, {
        open: (url, cible, options) => {
            const onglet = {
                opener: {},
                location: { href: url },
                ferme: false,
                close() {
                    this.ferme = true;
                },
            };
            ouvertures.push({ url, cible, options, onglet });
            return onglet;
        },
    });
    redirect("/odoo");
});

function cliquer(selecteur, init) {
    const el = queryOne(selecteur);
    const ev = new MouseEvent("click", { bubbles: true, cancelable: true, ...init });
    el.dispatchEvent(ev);
    return ev;
}

function clicDuMilieu(selecteur) {
    const el = queryOne(selecteur);
    const bas = new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 1 });
    el.dispatchEvent(bas);
    const aux = new MouseEvent("auxclick", { bubbles: true, cancelable: true, button: 1 });
    el.dispatchEvent(aux);
    return { bas, aux };
}

async function ouvrirAction(id) {
    await mountWithCleanup(WebClient);
    await getService("action").doAction(id);
    await animationFrame();
}

const PREMIERE_CELLULE = "tr.o_data_row:eq(1) td.o_data_cell";

test("Ctrl+clic ouvre l'adresse qu'Odoo pousse au clic simple, et la liste reste", async () => {
    await ouvrirAction(3);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    expect(ouvertures).toHaveLength(1);
    expect(ouvertures[0].cible).toBe("_blank");
    expect(ouvertures[0].options).toBe("noopener");
    expect(".o_list_view").toHaveCount(1);
    expect(".o_form_view").toHaveCount(0);
    expect(browser.location.href).toBe("http://example.com/odoo/action-3");

    // L'oracle : le clic simple, sur la même ligne, pousse cette adresse-là.
    await contains(PREMIERE_CELLULE).click();
    await animationFrame();
    expect(".o_form_view").toHaveCount(1);
    expect(browser.location.href).toBe("http://example.com/odoo/action-3/2");
    expect(ouvertures[0].url).toBe(browser.location.href);
    expect(ouvertures).toHaveLength(1);
});

test("Cmd+clic (Mac) ouvre aussi dans un nouvel onglet", async () => {
    await ouvrirAction(3);
    cliquer(PREMIERE_CELLULE, { metaKey: true });
    await animationFrame();
    expect(ouvertures.map((o) => o.url)).toEqual(["http://example.com/odoo/action-3/2"]);
    expect(".o_form_view").toHaveCount(0);
});

test("le clic du milieu ouvre dans un nouvel onglet et bloque le défilement auto", async () => {
    await ouvrirAction(3);
    const { bas, aux } = clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(bas.defaultPrevented).toBe(true);
    expect(aux.defaultPrevented).toBe(true);
    expect(ouvertures.map((o) => o.url)).toEqual(["http://example.com/odoo/action-3/2"]);
    expect(".o_form_view").toHaveCount(0);
});

test("le clic simple ne change pas : même onglet, rien d'ouvert", async () => {
    await ouvrirAction(3);
    await contains(PREMIERE_CELLULE).click();
    await animationFrame();
    expect(".o_form_view").toHaveCount(1);
    expect(ouvertures).toHaveLength(0);
});

for (const [nom, init] of [
    ["Ctrl+Maj+clic", { ctrlKey: true, shiftKey: true }],
    ["Ctrl+Alt+clic", { ctrlKey: true, altKey: true }],
]) {
    test(`${nom} garde le geste d'Odoo`, async () => {
        await ouvrirAction(3);
        cliquer(PREMIERE_CELLULE, init);
        await animationFrame();
        expect(ouvertures).toHaveLength(0);
        expect(".o_form_view").toHaveCount(1);
    });
}

test("Ctrl+clic sur la case à cocher sélectionne, n'ouvre rien", async () => {
    await ouvrirAction(3);
    cliquer("tr.o_data_row:eq(1) td.o_list_record_selector input", { ctrlKey: true });
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect("tr.o_data_row:eq(1) td.o_list_record_selector input").toBeChecked();
});

test("clic du milieu sur la case à cocher : rien d'ouvert", async () => {
    await ouvrirAction(3);
    const { bas } = clicDuMilieu("tr.o_data_row:eq(1) td.o_list_record_selector input");
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect(bas.defaultPrevented).toBe(false);
});

test("liste modifiable en ligne : rien d'ouvert, la ligne passe en édition", async () => {
    await ouvrirAction(5);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect("tr.o_data_row.o_selected_row").toHaveCount(1);
});

test("édition multiple : une ligne non cochée s'ouvre dans un onglet", async () => {
    await ouvrirAction(7);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures.map((o) => o.url)).toEqual([
        "http://example.com/odoo/action-7/2",
        "http://example.com/odoo/action-7/2",
    ]);
    expect(".o_form_view").toHaveCount(0);
});

test("édition multiple : une ligne cochée garde l'édition d'Odoo", async () => {
    await ouvrirAction(7);
    await contains("tr.o_data_row:eq(1) td.o_list_record_selector input").click();
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect("tr.o_data_row.o_selected_row").toHaveCount(1);
});

test("liste no_open : rien d'ouvert", async () => {
    await ouvrirAction(6);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
});

test("sous-liste d'une fiche : rien d'ouvert", async () => {
    await ouvrirAction(3);
    await contains("tr.o_data_row:eq(0) td.o_data_cell").click();
    await animationFrame();
    expect(".o_form_view .o_field_x2many_list tr.o_data_row").toHaveCount(1);
    cliquer(".o_field_x2many_list tr.o_data_row td.o_data_cell", { ctrlKey: true });
    await animationFrame();
    clicDuMilieu(".o_field_x2many_list tr.o_data_row td.o_data_cell");
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
});

test("sous-liste sous une adresse sans fiche (paramètres) : rien d'ouvert", async () => {
    // Une page de paramètres n'a pas de resId dans l'adresse : seule la garde des
    // sous-listes empêche alors d'ouvrir /odoo/action-3/2 pour une ligne de sous-liste.
    await ouvrirAction(3);
    await contains("tr.o_data_row:eq(0) td.o_data_cell").click();
    await animationFrame();
    router.pushState({ actionStack: [{ action: 3 }], action: 3, resId: undefined }, { replace: true });
    await animationFrame();
    await animationFrame();
    expect(router.current.actionStack).toHaveLength(1);
    expect(router.current.actionStack[0].action).toBe(3);
    expect(router.current.actionStack[0].resId).toBe(undefined);
    cliquer(".o_field_x2many_list tr.o_data_row td.o_data_cell", { ctrlKey: true });
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
});

test("action sans vue formulaire : rien d'ouvert, comme le clic simple", async () => {
    await ouvrirAction(8);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect(".o_list_view").toHaveCount(1);
});

test("contrôleur qui surcharge openRecord : son geste, aucun onglet", async () => {
    await ouvrirAction(9);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    const { bas } = clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect(surcharges).toEqual([2]);
    expect(bas.defaultPrevented).toBe(false);
});

test("rendu qui surcharge onCellClicked : son geste, et le clic du milieu n'ouvre rien", async () => {
    await ouvrirAction(10);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    const { bas } = clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect(surcharges).toEqual([-2]);
    expect(bas.defaultPrevented).toBe(false);
});

test("liste d'un dialogue de sélection : elle sélectionne, aucun onglet", async () => {
    await ouvrirAction(3);
    const choisis = [];
    getService("dialog").add(SelectCreateDialog, {
        resModel: "partner",
        title: "Choisir",
        onSelected: (ids) => choisis.push(...ids),
    });
    await animationFrame();
    cliquer(".modal tr.o_data_row:eq(1) td.o_data_cell", { ctrlKey: true });
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect(choisis).toEqual([2]);
});

test("Mes activités : Ctrl+clic ouvre le document lié dans un onglet, la liste reste", async () => {
    await ouvrirAction(20);
    cliquer("tr.o_data_row:eq(0) td.o_data_cell", { ctrlKey: true });
    // L'onglet s'ouvre pendant le geste, avant la réponse du serveur.
    expect(ouvertures).toHaveLength(1);
    expect(ouvertures[0].url).toBe("");
    expect(ouvertures[0].onglet.opener).toBe(null);
    await animationFrame();
    await animationFrame();
    expect(appels).toEqual([[11]]);
    expect(ouvertures[0].onglet.location.href).toBe("http://example.com/odoo/m-partner/1");
    expect(".o_list_view").toHaveCount(1);
    expect(".o_form_view").toHaveCount(0);
    clicDuMilieu("tr.o_data_row:eq(1) td.o_data_cell");
    await animationFrame();
    await animationFrame();
    expect(ouvertures[1].onglet.location.href).toBe("http://example.com/odoo/m-partner/2");
});

test("Mes activités : une réponse qui ne se rouvre pas referme l'onglet", async () => {
    await ouvrirAction(20);
    cliquer("tr.o_data_row:eq(2) td.o_data_cell", { ctrlKey: true });
    await animationFrame();
    await animationFrame();
    expect(appels).toEqual([[13]]);
    expect(ouvertures[0].onglet.ferme).toBe(true);
});

test("méthode de ligne hors liste blanche : aucun onglet, geste d'Odoo", async () => {
    await ouvrirAction(21);
    const { bas } = clicDuMilieu(PREMIERE_CELLULE);
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    expect(appels).toEqual([]);
    expect(bas.defaultPrevented).toBe(false);
    cliquer(PREMIERE_CELLULE, { ctrlKey: true });
    await animationFrame();
    await animationFrame();
    expect(ouvertures).toHaveLength(0);
    // Le Ctrl+clic a fait ce que fait le clic simple : appeler la méthode, une fois.
    expect(appels).toEqual([["ecrit", 2]]);
});

test("urlDeLAction : seule une fenêtre de fiche se rouvre par une adresse", async () => {
    const base = { type: "ir.actions.act_window", res_model: "res.partner", res_id: 5 };
    expect(urlDeLAction(base)).toBe("/odoo/res.partner/5");
    expect(urlDeLAction({ ...base, target: "current" }, [1, 3])).toBe(
        "/odoo/res.partner/5?cids=1-3"
    );
    expect(urlDeLAction({ ...base, views: [[337, "form"]] })).toBe(
        "/odoo/res.partner/5?view_id=337"
    );
    expect(urlDeLAction({ ...base, target: "new" })).toBe(null);
    expect(urlDeLAction({ ...base, res_id: false })).toBe(null);
    expect(urlDeLAction({ ...base, type: "ir.actions.client" })).toBe(null);
    expect(urlDeLAction(false)).toBe(null);
});

test("urlDeLaFiche suit la pile d'actions, bouton intelligent compris", async () => {
    expect(urlDeLaFiche({ actionStack: [{ action: 12, view_type: "list" }] }, 45)).toBe(
        "/odoo/action-12/45"
    );
    expect(
        urlDeLaFiche(
            {
                actionStack: [
                    { action: 3, resId: 7 },
                    { action: 12, active_id: 7, view_type: "list" },
                ],
            },
            45
        )
    ).toBe("/odoo/action-3/7/action-12/45");
    expect(urlDeLaFiche({ actionStack: [{ action: "contacts" }] }, 9)).toBe("/odoo/contacts/9");
    // Pas de pile, ou une pile qui finit déjà sur une fiche : on ne devine pas.
    expect(urlDeLaFiche({}, 45)).toBe(null);
    expect(urlDeLaFiche({ actionStack: [{ action: 3, resId: 7 }] }, 45)).toBe(null);
    // Action sans identifiant : l'adresse perdrait sa vue et son contexte.
    expect(urlDeLaFiche({ actionStack: [{ model: "res.partner" }] }, 45)).toBe(null);
    // Plusieurs sociétés : celles de l'onglet suivent dans l'adresse.
    expect(urlDeLaFiche({ actionStack: [{ action: 12 }] }, 45, [1, 3])).toBe(
        "/odoo/action-12/45?cids=1-3"
    );
    expect(urlDeLaFiche({ actionStack: [{ action: 12 }] }, 45, undefined)).toBe(
        "/odoo/action-12/45"
    );
});
