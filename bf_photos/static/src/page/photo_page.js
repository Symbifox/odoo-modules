/* bf_photos: shared photo page (justified rows, date scroller, viewer). No dependency. */
(function () {
    "use strict";
    var KEY = "bfPhotosRowHeight", GAP = 4;
    var slider = document.getElementById("rowh");
    var stored = parseInt(localStorage.getItem(KEY), 10);
    var H = stored || (window.innerWidth < 600 ? 150 : 240);
    slider.value = H;
    var figs = Array.prototype.slice.call(document.querySelectorAll("figure"));

    function place(row, h) {
        row.forEach(function (f) {
            var w = Math.floor(f._r * h * 100) / 100;
            f.style.width = w + "px";
            f.style.height = Math.round(h) + "px";
            f.firstElementChild.sizes = Math.ceil(w) + "px";
        });
    }
    function layout() {
        document.querySelectorAll(".rows").forEach(function (box) {
            var W = box.clientWidth - 1, row = [], sum = 0;
            Array.prototype.forEach.call(box.children, function (f) {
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

    // --- date scroller -----------------------------------------------------
    var rail = document.getElementById("rail"), now = rail.firstElementChild;
    var bubble = document.getElementById("bubble"), secs = [];
    function buildRail() {
        Array.prototype.slice.call(rail.querySelectorAll(".tick")).forEach(function (t) { t.remove(); });
        var total = document.documentElement.scrollHeight;
        var all = Array.prototype.slice.call(document.querySelectorAll("section"));
        var months = {};
        all.forEach(function (s) { if (s.dataset.month) { months[s.dataset.month] = 1; } });
        var oneMonth = Object.keys(months).length <= 1, last = null;
        secs = all.map(function (s) { return { top: s.offsetTop, el: s }; });
        secs.forEach(function (x) {
            var t = document.createElement("div");
            t.className = "tick";
            t.style.top = (100 * x.top / total) + "%";
            var mark = oneMonth ? x.el.dataset.day : x.el.dataset.month;
            if (mark && mark !== last) { t.className = "tick m"; t.textContent = mark; last = mark; }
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
        bubble.textContent = x.el.dataset.label || x.el.querySelector("h2").textContent;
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
    var lb = document.getElementById("lb"), lbImg = lb.querySelector("img"), cap = lb.querySelector(".cap");
    var labels = { pub: document.getElementById("label-pub").textContent,
                   raw: document.getElementById("label-raw").textContent }, at = -1;
    function link(href, text) {
        var a = document.createElement("a");
        a.href = href; a.textContent = text; a.rel = "noopener noreferrer";
        return a;
    }
    function show(i) {
        at = (i + figs.length) % figs.length;
        var f = figs[at];
        lbImg.src = f.dataset.full;
        lbImg.alt = f.firstElementChild.alt;
        cap.textContent = f.dataset.caption || "";
        if (f.dataset.pub) { cap.appendChild(link(f.dataset.pub, labels.pub)); }
        if (f.dataset.raw) { cap.appendChild(link(f.dataset.raw, labels.raw)); }
        lb.hidden = false;
    }
    function close() { lb.hidden = true; lbImg.removeAttribute("src"); }
    figs.forEach(function (f, i) { f.addEventListener("click", function () { show(i); }); });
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
    layout();
}());
