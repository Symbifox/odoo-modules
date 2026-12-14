/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";

const MODEL = "sms.archive.thread";

// ⚠️ `SmsMessenger` n'est pas exporté par son module : on le reprend au
// registre des actions clientes, comme bf_contact_absence_sms.
const Messagerie = registry.category("actions").get("sms_archive_messenger", null);

if (Messagerie) {
    patch(Messagerie.prototype, {
        setup() {
            super.setup(...arguments);
            // Geste « Ajouter à un carnet » : une carte dans un carnet
            // personnel ; le fil prend le nom par le serveur, puis suit la carte.
            this.bookState = useState({
                books: [],
                defaultBookId: false,
                // Fil dont la boîte est ouverte : changer de fil la referme.
                threadId: null,
                name: "",
                bookId: false,
                busy: false,
            });
            this._bookRenamedCb = (payload) => this._onBookRenamed(payload);
            onWillStart(async () => {
                await this.loadBooks();
                this.busService.subscribe("sms.archive/renamed", this._bookRenamedCb);
            });
            onWillUnmount(() => {
                this.busService.unsubscribe("sms.archive/renamed", this._bookRenamedCb);
            });
        },

        async loadBooks() {
            try {
                this._setBooks(await this.orm.call(MODEL, "messenger_dav_books", []));
            } catch {
                // Sans carnets lisibles, pas de geste : la Messagerie s'ouvre quand même.
                this._setBooks({ books: [], default_book_id: false });
            }
        },

        _setBooks(res) {
            this.bookState.books = (res && res.books) || [];
            this.bookState.defaultBookId = (res && res.default_book_id) || false;
            if (!this.bookState.books.some((b) => b.id === this.bookState.bookId)) {
                this.bookState.bookId = this.bookState.defaultBookId;
            }
        },

        get canAddToBook() {
            const t = this.state.activeThread;
            return Boolean(t && t.can_add_to_book && this.bookState.books.length);
        },

        get bookBoxOpen() {
            return (
                this.canAddToBook &&
                this.bookState.threadId !== null &&
                this.bookState.threadId === this.state.activeThreadId
            );
        },

        bookLabel(book) {
            if (!book) {
                return "";
            }
            return book.is_mine
                ? book.name
                : _t("%(book)s (%(owner)s)", { book: book.name, owner: book.owner_name });
        },

        toggleBookMode() {
            if (this.bookBoxOpen) {
                this.bookState.threadId = null;
                return;
            }
            this.state.linkMode = false;
            this.bookState.threadId = this.state.activeThreadId;
            this.bookState.name = "";
            if (!this.bookState.books.some((b) => b.id === this.bookState.bookId)) {
                this.bookState.bookId = this.bookState.defaultBookId;
            }
        },

        onBookNameInput(ev) {
            this.bookState.name = ev.target.value;
        },

        onBookChange(ev) {
            this.bookState.bookId = parseInt(ev.target.value, 10) || false;
        },

        onBookKeydown(ev) {
            if (ev.key === "Enter") {
                ev.preventDefault();
                this.addToBook();
            } else if (ev.key === "Escape") {
                this.bookState.threadId = null;
            }
        },

        async addToBook() {
            const name = this.bookState.name.trim();
            if (!name || !this.bookState.bookId || this.bookState.busy) {
                return;
            }
            this.bookState.busy = true;
            try {
                const res = await this.orm.call(MODEL, "messenger_add_to_book", [
                    this.state.activeThreadId,
                    this.bookState.bookId,
                    name,
                ]);
                this._setBooks(res);
                if (res.thread && res.thread.id === this.state.activeThreadId) {
                    this.state.activeThread = res.thread;
                }
                this.bookState.threadId = null;
                this.notification.add(
                    res.named
                        ? _t("Added to the address book")
                        : _t(
                              "Added to the address book, but another card gives this number a different name: the conversation does not take this one."
                          ),
                    { type: res.named ? "success" : "warning" }
                );
                await this.loadThreads();
            } finally {
                this.bookState.busy = false;
            }
        },

        async _onBookRenamed(payload) {
            // Une carte a changé ailleurs (téléphone, autre onglet) : la liste se
            // relit, et le fil ouvert reprend son nom.
            const ids = (payload && payload.thread_ids) || [];
            await this.loadThreads();
            if (this.state.activeThreadId && ids.includes(this.state.activeThreadId)) {
                const fresh = this.state.threads.find((t) => t.id === this.state.activeThreadId);
                if (fresh) {
                    this.state.activeThread = fresh;
                }
            }
        },
    });
}
