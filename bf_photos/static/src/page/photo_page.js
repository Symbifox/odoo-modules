/* bf_photos: shared photo page (justified rows, grouping, date scroller, viewer, map). No dependency.

   18.0.12.0.0: the page opens grouped as its author chose (day, month, year or place, oldest or
   newest first); a visitor may choose another grouping or order, on their side only. The groups
   are rebuilt here from each photo's data, with the same rules as the server (controllers/pages.py,
   _sections): keep the two in step. The map, when the author turned it on, loads Leaflet only once
   opened; its positions come rounded to about 1 km from the server, never better.

   18.0.13.1.0: the rows show the page's own reduced copies (one address each, kept by the
   browser), sized before this script runs so that the browser loads only what is near the screen;
   the map's pins show the same copies, are drawn again on zoom only (not on every move), and
   Leaflet is fetched ahead once the page has loaded; the viewer fetches the next photo ahead. */
(function () {
    "use strict";
    var KEY = "bfPhotosRowHeight", GAP = 4, CLUSTER_PX = 64;
    var TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
    var LEAFLET = "/bf_photos/static/lib/leaflet/leaflet";
    var slider = document.getElementById("rowh");
    var stored = parseInt(localStorage.getItem(KEY), 10);
    // the look's own row height (CSS --rowh), unless the visitor chose one
    var H = stored || parseInt(getComputedStyle(document.body).getPropertyValue("--rowh"), 10)
        || (window.innerWidth < 600 ? 150 : 240);
    slider.value = H;
    var box = document.getElementById("sections");
    var groupSel = document.getElementById("groupby"), orderSel = document.getElementById("order");
    function text(id) { var el = document.getElementById(id); return el ? el.textContent : ""; }
    var labels = { pub: text("label-pub"), raw: text("label-raw"), nodate: text("label-nodate"),
                   noplace: text("label-noplace"), photos: text("label-photos"), photo: text("label-photo") };
    function count(n) { return n === 1 && labels.photo ? labels.photo : labels.photos.replace("%s", n); }
    // 18.0.15.0.0: the author's text under a group, for the grouping it was written for
    var notes = {};
    Array.prototype.forEach.call(document.querySelectorAll("#notes p"), function (p) {
        notes[p.dataset.by + "|" + p.dataset.key] = p.textContent;
    });
    var figs = Array.prototype.slice.call(document.querySelectorAll("figure"));
    figs.forEach(function (f) { f._seq = parseInt(f.dataset.seq, 10) || 0; });

    // --- grouping ----------------------------------------------------------
    // the photo's rank in time among the dated ones (the page never carries the hour)
    function instant(f) { return f.dataset.t ? parseInt(f.dataset.t, 10) : null; }
    function byKey(a, b) { return a.key < b.key ? -1 : (a.key > b.key ? 1 : 0); }
    function regroup(by, order) {
        // a Map: a place may be called anything, "__proto__" or "hasOwnProperty" included
        var desc = order === "desc", groups = new Map(), list = [];
        figs.forEach(function (f) {
            var k = f.dataset["k" + by] || "";
            if (!groups.has(k)) { groups.set(k, { key: k, figs: [] }); list.push(groups.get(k)); }
            groups.get(k).figs.push(f);
        });
        list.forEach(function (g) {
            var dated = g.figs.filter(function (f) { return instant(f) !== null; });
            var undated = g.figs.filter(function (f) { return instant(f) === null; });
            dated.sort(function (a, b) {
                var d = (instant(a) - instant(b)) || (a._seq - b._seq);
                return desc ? -d : d;
            });
            undated.sort(function (a, b) { return a._seq - b._seq; });
            g.figs = dated.concat(undated);
        });
        var named = list.filter(function (g) { return g.key; });
        var nameless = list.filter(function (g) { return !g.key; });
        if (by === "place") {
            named.sort(function (a, b) {
                var ta = instant(a.figs[0]), tb = instant(b.figs[0]);
                if ((ta === null) !== (tb === null)) { return ta === null ? 1 : -1; }
                if (ta !== null && ta !== tb) { return desc ? tb - ta : ta - tb; }
                return byKey(a, b);
            });
        } else {
            named.sort(function (a, b) { return desc ? byKey(b, a) : byKey(a, b); });
        }
        box.textContent = "";
        named.concat(nameless).forEach(function (g) {
            var first = g.figs[0].dataset, sec = document.createElement("section");
            var label = !g.key ? (by === "place" ? labels.noplace : labels.nodate)
                : ({ day: first.lday, month: first.lmonth, year: g.key, place: g.key })[by];
            sec.dataset.key = g.key;
            sec.dataset.label = label;
            // the scroller's marks: the month of a day (its number when all are in one month), else the group
            sec.dataset.mark = !g.key ? "" : (by === "day" ? first.mday : label);
            sec.dataset.day = by === "day" && g.key ? first.dnum : "";
            var h2 = document.createElement("h2"), n = document.createElement("span");
            h2.textContent = label;
            n.className = "n";
            n.textContent = " " + count(g.figs.length);
            h2.appendChild(n);
            var rows = document.createElement("div");
            rows.className = "rows";
            g.figs.forEach(function (f) { rows.appendChild(f); });
            sec.appendChild(h2);
            var note = notes[by + "|" + (g.key || "")];
            if (note) {
                var p = document.createElement("p");
                p.className = "note";
                p.textContent = note; // text, never markup
                sec.appendChild(p);
            }
            sec.appendChild(rows);
            box.appendChild(sec);
        });
        figs = Array.prototype.slice.call(box.querySelectorAll("figure"));
        layout();
    }

    // --- justified rows ----------------------------------------------------
    function place(row, h) {
        row.forEach(function (f) {
            var w = Math.floor(f._r * h * 100) / 100;
            f.style.width = w + "px";
            f.style.height = Math.round(h) + "px";
        });
    }
    function layout() {
        document.querySelectorAll(".rows").forEach(function (rowsBox) {
            // the look's own gap (CSS --gap): a wider one than counted here pushed a photo to the next row
            var gap = parseFloat(getComputedStyle(rowsBox).columnGap);
            GAP = isNaN(gap) ? GAP : gap;
            var W = rowsBox.clientWidth - 1, row = [], sum = 0;
            Array.prototype.forEach.call(rowsBox.children, function (f) {
                f._r = Math.min(Math.max(parseFloat(f.dataset.ratio) || 1.5, 0.2), 6);
                row.push(f);
                sum += f._r;
                var h = (W - GAP * (row.length - 1)) / sum;
                if (h <= H) { place(row, h); row = []; sum = 0; }
            });
            if (row.length) { place(row, Math.min(H, (W - GAP * (row.length - 1)) / sum)); }
        });
        buildRail();
    }

    // --- scroller ----------------------------------------------------------
    var rail = document.getElementById("rail"), now = rail.firstElementChild;
    var bubble = document.getElementById("bubble"), secs = [];
    function buildRail() {
        Array.prototype.slice.call(rail.querySelectorAll(".tick")).forEach(function (t) { t.remove(); });
        var total = document.documentElement.scrollHeight;
        var all = Array.prototype.slice.call(box.querySelectorAll("section"));
        var marks = {};
        all.forEach(function (s) { if (s.dataset.mark) { marks[s.dataset.mark] = 1; } });
        var oneMark = Object.keys(marks).length <= 1, last = null, lastTop = -100;
        secs = all.map(function (s) { return { top: s.offsetTop, el: s }; });
        secs.forEach(function (x) {
            var t = document.createElement("div"), top = 100 * x.top / total;
            t.className = "tick";
            t.style.top = top + "%";
            var mark = oneMark && x.el.dataset.day ? x.el.dataset.day : x.el.dataset.mark;
            // a label too close to the one above it is left out (the tick and the bubble stay)
            if (mark && mark !== last && top - lastTop >= 2.5) {
                t.className = "tick m"; t.textContent = mark; last = mark; lastTop = top;
            }
            rail.appendChild(t);
        });
        moveNow();
    }
    function sectionAt(y) {
        var found = secs[0];
        secs.forEach(function (x) { if (x.top <= y + 1) { found = x; } });
        return found;
    }
    function moveNow() {
        var total = document.documentElement.scrollHeight;
        now.style.top = (100 * window.scrollY / total) + "%";
    }
    function fraction(e) {
        var r = rail.getBoundingClientRect();
        return Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1);
    }
    function showBubble(e) {
        var x = sectionAt(fraction(e) * document.documentElement.scrollHeight);
        if (!x) { return; }
        bubble.textContent = x.el.dataset.label || x.el.querySelector("h2").firstChild.textContent.trim();
        bubble.style.top = e.clientY + "px";
        bubble.hidden = false;
    }
    var dragging = false;
    function jump(e) {
        window.scrollTo(0, fraction(e) * document.documentElement.scrollHeight - 0.2 * window.innerHeight);
    }
    rail.addEventListener("pointermove", function (e) { showBubble(e); if (dragging) { jump(e); } });
    rail.addEventListener("pointerleave", function () { if (!dragging) { bubble.hidden = true; } });
    rail.addEventListener("pointerdown", function (e) { dragging = true; rail.setPointerCapture(e.pointerId); showBubble(e); jump(e); });
    rail.addEventListener("pointerup", function () { dragging = false; bubble.hidden = true; });
    window.addEventListener("scroll", moveNow, { passive: true });

    // --- viewer ------------------------------------------------------------
    var lb = document.getElementById("lb"), lbImg = lb.querySelector("img"), cap = lb.querySelector(".cap"), at = -1;
    function link(href, label) {
        var a = document.createElement("a");
        a.href = href; a.textContent = label; a.rel = "noopener noreferrer";
        return a;
    }
    var ahead = new Image();
    function show(i) {
        at = (i + figs.length) % figs.length;
        var f = figs[at];
        lbImg.src = f.dataset.full;
        // the next photo, fetched while this one is looked at
        ahead.src = figs[(at + 1) % figs.length].dataset.full;
        lbImg.alt = f.firstElementChild.alt;
        cap.textContent = f.dataset.caption || "";
        if (f.dataset.pub) { cap.appendChild(link(f.dataset.pub, labels.pub)); }
        if (f.dataset.raw) { cap.appendChild(link(f.dataset.raw, labels.raw)); }
        lb.hidden = false;
    }
    function close() { lb.hidden = true; lbImg.removeAttribute("src"); }
    box.addEventListener("click", function (e) {
        var f = e.target.closest("figure");
        if (f) { show(figs.indexOf(f)); }
    });
    box.addEventListener("keydown", function (e) {
        var f = e.target.closest("figure");
        if (f && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); show(figs.indexOf(f)); }
    });
    lb.querySelector(".x").addEventListener("click", close);
    lb.querySelector(".prev").addEventListener("click", function () { show(at - 1); });
    lb.querySelector(".next").addEventListener("click", function () { show(at + 1); });
    lb.addEventListener("click", function (e) { if (e.target === lb) { close(); } });
    document.addEventListener("keydown", function (e) {
        if (lb.hidden) { return; }
        if (e.key === "Escape") { close(); }
        if (e.key === "ArrowLeft") { show(at - 1); }
        if (e.key === "ArrowRight") { show(at + 1); }
    });

    // --- map ---------------------------------------------------------------
    var mapBtn = document.getElementById("mapbtn"), mapEl = document.getElementById("map");
    var mapNote = document.getElementById("mapnote"), map = null, pins = null, leafletAsked = false;
    function located() { return figs.filter(function (f) { return f.dataset.lat && f.dataset.lon; }); }
    function point(f) { return [parseFloat(f.dataset.lat), parseFloat(f.dataset.lon)]; }
    var leafletWaiting = [];
    function loadLeaflet(done) {
        if (window.L) { done(); return; }
        // fetched once; whoever asks while it loads (a click after the early fetch) is called then
        leafletWaiting.push(done);
        if (leafletAsked) { return; }
        leafletAsked = true;
        var css = document.createElement("link");
        css.rel = "stylesheet"; css.href = LEAFLET + ".css";
        document.head.appendChild(css);
        var js = document.createElement("script");
        js.src = LEAFLET + ".js";
        js.onerror = function () { leafletAsked = false; }; // tried again at the next click
        js.onload = function () {
            var waiting = leafletWaiting;
            leafletWaiting = [];
            waiting.forEach(function (fn) { fn(); });
        };
        document.head.appendChild(js);
    }
    function drawPins() {
        var L = window.L;
        pins.clearLayers();
        var zoom = map.getZoom(), cells = {};
        located().forEach(function (f) {
            var p = map.project(point(f), zoom);
            var k = Math.floor(p.x / CLUSTER_PX) + ":" + Math.floor(p.y / CLUSTER_PX);
            (cells[k] = cells[k] || []).push(f);
        });
        Object.keys(cells).forEach(function (k) {
            var group = cells[k], lead = group[0];
            var lat = 0, lon = 0;
            group.forEach(function (f) { var q = point(f); lat += q[0]; lon += q[1]; });
            var el = document.createElement("div");
            el.className = "pin";
            var img = document.createElement("img");
            // the row's own copy: already in the browser once the row has shown it
            img.src = lead.firstElementChild.currentSrc || lead.firstElementChild.getAttribute("src");
            img.alt = "";
            el.appendChild(img);
            if (group.length > 1) {
                var n = document.createElement("span");
                n.textContent = group.length;
                el.appendChild(n);
            }
            var title = group.length > 1 ? labels.photos.replace("%s", group.length) : (lead.dataset.caption || "");
            var marker = L.marker([lat / group.length, lon / group.length], {
                icon: L.divIcon({ className: "", html: el, iconSize: [52, 52], iconAnchor: [26, 26] }),
                title: title, keyboard: true,
            }).addTo(pins);
            marker.on("click", function () {
                var same = group.every(function (f) { return f.dataset.lat === lead.dataset.lat && f.dataset.lon === lead.dataset.lon; });
                if (group.length > 1 && !same && zoom < map.getMaxZoom()) {
                    map.fitBounds(L.latLngBounds(group.map(point)), { padding: [60, 60], maxZoom: zoom + 3 });
                } else {
                    show(figs.indexOf(lead)); // the viewer moves on to the others from there
                }
            });
        });
    }
    function drawMap() {
        var L = window.L;
        if (!L || map) { return; }
        map = L.map(mapEl, { zoomControl: true });
        L.tileLayer(TILES, {
            // the tile server sees the area shown and this site's name, never the page's address
            maxZoom: 16, referrerPolicy: "strict-origin",
            attribution: '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">© OpenStreetMap</a>',
        }).addTo(map);
        map.attributionControl.setPrefix(false);
        pins = L.layerGroup().addTo(map);
        // the pins group by screen distance: only a zoom changes them, not a move
        map.on("zoomend", drawPins);
        var pts = located().map(point);
        map.fitBounds(L.latLngBounds(pts), { padding: [40, 40], maxZoom: 13 });
        drawPins();
    }
    if (mapBtn) {
        // fetched ahead: once the page is loaded, or as soon as the button is approached
        var warm = function () { loadLeaflet(function () {}); };
        mapBtn.addEventListener("pointerenter", warm);
        mapBtn.addEventListener("focus", warm);
        window.addEventListener("load", function () { setTimeout(warm, 1500); });
        mapBtn.addEventListener("click", function () {
            var open = mapEl.hidden;
            mapEl.hidden = !open;
            mapNote.hidden = !open;
            mapBtn.setAttribute("aria-pressed", open ? "true" : "false");
            if (open) {
                loadLeaflet(function () { drawMap(); if (map) { map.invalidateSize(); } });
            }
            buildRail();
        });
    }

    // --- controls ----------------------------------------------------------
    function regroupNow() { regroup(groupSel.value, orderSel.value); if (map) { drawPins(); } }
    groupSel.addEventListener("change", regroupNow);
    orderSel.addEventListener("change", regroupNow);
    slider.addEventListener("input", function () {
        H = parseInt(slider.value, 10);
        localStorage.setItem(KEY, H);
        layout();
    });
    var lastWidth = 0;
    if (window.ResizeObserver) {
        new ResizeObserver(function (entries) {
            var w = Math.round(entries[0].contentRect.width);
            if (w !== lastWidth) { lastWidth = w; layout(); }
        }).observe(document.querySelector("main"));
    }
    window.addEventListener("load", buildRail);
    // a browser may restore the visitor's last choice in the selects: shown as they say
    regroup(groupSel.value, orderSel.value);
    // 18.0.15.0.0: the page opens with its map shown when its author asks for it
    if (mapBtn && document.body.dataset.mapopen) { mapBtn.click(); }
}());
