(function () {
  // Phone menu
  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-nav-toggle]");
    if (t && !t.closest("#sidebar")) { var n = document.getElementById("mainnav"); var open = n.classList.toggle("open"); t.setAttribute("aria-expanded", open); }
  });
  // Elegant menu drop-downs: click to pin open, click elsewhere or Escape to close
  document.addEventListener("click", function (e) {
    var button = e.target.closest("[data-nav-drop]");
    var current = button ? button.closest(".navdrop") : null;
    document.querySelectorAll(".navdrop.open").forEach(function (d) {
      if (d !== current) { d.classList.remove("open"); var b = d.querySelector("[data-nav-drop]"); if (b) b.setAttribute("aria-expanded", "false"); }
    });
    if (button) {
      var open = current.classList.toggle("open");
      button.setAttribute("aria-expanded", open);
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    document.querySelectorAll(".navdrop.open").forEach(function (d) {
      d.classList.remove("open");
      var b = d.querySelector("[data-nav-drop]");
      if (b) { b.setAttribute("aria-expanded", "false"); b.focus(); }
    });
  });
  // "Are you sure?" on delete buttons
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });
  // Status drop-downs save when changed
  document.addEventListener("change", function (e) {
    if (e.target.hasAttribute("data-autosubmit")) e.target.form.submit();
    if (e.target.hasAttribute("data-color-label")) { var c = e.target.parentNode.querySelector("code"); if (c) c.textContent = e.target.value; }
  });
  // Register helpers and report printing
  document.addEventListener("click", function (e) {
    var mark = e.target.closest("[data-mark-all]");
    if (mark) {
      var value = mark.getAttribute("data-mark-all");
      document.querySelectorAll("select[data-attendance]").forEach(function (select) { select.value = value; });
    }
    if (e.target.closest("[data-print]")) window.print();
  });
})();

// Copy buttons (invitation links)
document.addEventListener("click", function (e) {
  var button = e.target.closest("[data-copy]");
  if (!button) return;
  var input = document.querySelector(button.getAttribute("data-copy"));
  if (!input) return;
  input.focus(); input.select();
  if (input.setSelectionRange) input.setSelectionRange(0, input.value.length);
  function done() {
    var old = button.textContent;
    button.textContent = "Copied";
    setTimeout(function () { button.textContent = old; }, 1800);
  }
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(input.value).then(done, function () {
      try { document.execCommand("copy"); done(); } catch (_) {}
    });
  } else {
    try { document.execCommand("copy"); done(); } catch (_) {}
  }
});

// Gallery lightbox: click a photo, then use arrows, swipe or Escape
(function () {
  var items = Array.prototype.slice.call(document.querySelectorAll("[data-lightbox]"));
  if (!items.length) return;
  var box = document.createElement("div");
  box.className = "lightbox";
  box.hidden = true;
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  box.setAttribute("aria-label", "Photo viewer");
  box.innerHTML =
    '<span class="lb-count" aria-hidden="true"></span>' +
    '<button type="button" class="lb-btn lb-close" aria-label="Close photo viewer">&times;</button>' +
    '<button type="button" class="lb-btn lb-prev" aria-label="Previous photo">&lsaquo;</button>' +
    '<img alt="">' +
    '<button type="button" class="lb-btn lb-next" aria-label="Next photo">&rsaquo;</button>' +
    '<p class="lb-cap"></p>';
  document.body.appendChild(box);
  var img = box.querySelector("img"), cap = box.querySelector(".lb-cap"), count = box.querySelector(".lb-count");
  var closeBtn = box.querySelector(".lb-close"), prevBtn = box.querySelector(".lb-prev"), nextBtn = box.querySelector(".lb-next");
  var index = 0, lastFocus = null;
  function show(n) {
    index = (n + items.length) % items.length;
    var item = items[index];
    img.src = item.getAttribute("data-src");
    img.alt = item.querySelector("img") ? item.querySelector("img").alt : "";
    var graded = item.querySelector("img[data-grade]");
    if (graded) { img.setAttribute("style", graded.getAttribute("data-grade")); img.classList.add("photograded"); }
    else { img.removeAttribute("style"); img.classList.remove("photograded"); }
    var text = item.getAttribute("data-caption") || "";
    cap.textContent = text;
    cap.hidden = !text;
    count.textContent = (index + 1) + " / " + items.length;
  }
  function open(n) {
    lastFocus = document.activeElement;
    show(n);
    box.hidden = false;
    document.body.classList.add("noscroll");
    closeBtn.focus();
  }
  function close() {
    box.hidden = true;
    img.removeAttribute("src");
    document.body.classList.remove("noscroll");
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  items.forEach(function (item, n) { item.addEventListener("click", function () { open(n); }); });
  closeBtn.addEventListener("click", close);
  prevBtn.addEventListener("click", function () { show(index - 1); });
  nextBtn.addEventListener("click", function () { show(index + 1); });
  box.addEventListener("click", function (e) { if (e.target === box) close(); });
  document.addEventListener("keydown", function (e) {
    if (box.hidden) return;
    if (e.key === "Escape") { close(); e.preventDefault(); }
    else if (e.key === "ArrowLeft") { show(index - 1); e.preventDefault(); }
    else if (e.key === "ArrowRight") { show(index + 1); e.preventDefault(); }
    else if (e.key === "Tab") {
      var focusable = [closeBtn, prevBtn, nextBtn];
      var at = focusable.indexOf(document.activeElement);
      if (at === -1) { closeBtn.focus(); e.preventDefault(); }
      else if (e.shiftKey && at === 0) { nextBtn.focus(); e.preventDefault(); }
      else if (!e.shiftKey && at === focusable.length - 1) { closeBtn.focus(); e.preventDefault(); }
    }
  });
  var startX = 0, startY = 0;
  box.addEventListener("touchstart", function (e) {
    var t = e.changedTouches[0]; startX = t.clientX; startY = t.clientY;
  }, { passive: true });
  box.addEventListener("touchend", function (e) {
    var t = e.changedTouches[0], dx = t.clientX - startX, dy = t.clientY - startY;
    if (Math.abs(dx) > 45 && Math.abs(dx) > Math.abs(dy)) show(index + (dx < 0 ? 1 : -1));
  }, { passive: true });
})();

// Branded loading beat: the school logo sits in the middle while a page loads,
// and comes back if leaving a page takes more than a moment.
(function () {
  var el = document.getElementById("pageloader");
  if (!el) return;
  var start = Date.now(), done = false, navPending = false, navTimer = null, navSafety = null;
  var min = document.body.classList.contains("adminbody") ? 0 : 450;
  function hide() {
    done = true;
    navPending = false;
    clearTimeout(navSafety);
    el.classList.remove("nav");
    el.classList.add("done");
    el.setAttribute("aria-hidden", "true");
  }
  function finish() { setTimeout(hide, Math.max(0, min - (Date.now() - start))); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", finish, { once: true });
  else finish();
  setTimeout(hide, 8000);

  function waiting() {
    if (navPending) return;
    navPending = true;
    navTimer = setTimeout(function () {
      done = false;
      el.style.animation = "none";
      el.classList.remove("done");
      el.classList.add("nav");
      el.removeAttribute("aria-hidden");
      navSafety = setTimeout(hide, 8000);
    }, 300);
  }
  function clear() { clearTimeout(navTimer); navPending = false; }

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
    var url = new URL(a.href, location.href);
    if (url.origin !== location.origin || url.protocol === "mailto:" || url.protocol === "tel:") return;
    if (url.pathname === location.pathname && url.search === location.search) return;
    waiting();
  });
  document.addEventListener("submit", function (e) {
    if (e.defaultPrevented || e.target.target) return;
    if (document.body.classList.contains("adminbody")) return;
    waiting();
  });
  window.addEventListener("pageshow", function (e) {
    if (e.persisted) { clear(); hide(); }
  });
  window.addEventListener("unload", clear);
})();

// Notification bell + WhatsApp-style chat toast poller.
// Every 8s: refresh alert/chat count badges from /social/status, and when a
// NEW incoming chat message appears, pop a toast with the sender and a
// snippet of their message (first poll only sets the baseline, no popup).
(function () {
  var alertBadges = document.querySelectorAll("[data-notif-count]");
  var chatBadges = document.querySelectorAll("[data-chat-count]");
  if (!alertBadges.length && !chatBadges.length && !document.getElementById("chat-toasts")) return;
  var lastId = 0, primed = false;
  try { lastId = parseInt(sessionStorage.getItem("chatToastLast") || "0", 10) || 0; } catch (e) {}
  function setBadges(list, n) {
    list.forEach(function (b) { b.textContent = n; b.hidden = !n; });
  }
  function showToast(latest) {
    var box = document.getElementById("chat-toasts");
    if (!box) return;
    box.innerHTML = "";
    var a = document.createElement("a");
    a.className = "chat-toast";
    a.href = latest.url || "#";
    var av = document.createElement("span");
    av.className = "avatar sm";
    av.textContent = (latest.sender || "?").slice(0, 1).toUpperCase();
    var main = document.createElement("span");
    main.className = "ct-main";
    var who = document.createElement("strong");
    who.textContent = latest.sender || "Someone";
    var snippet = document.createElement("small");
    snippet.textContent = latest.body || "Sent a message";
    main.appendChild(who);
    main.appendChild(snippet);
    var close = document.createElement("button");
    close.type = "button";
    close.className = "ct-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "\u00d7";
    close.addEventListener("click", function (e) { e.preventDefault(); box.innerHTML = ""; });
    a.appendChild(av); a.appendChild(main); a.appendChild(close);
    box.appendChild(a);
    setTimeout(function () { if (box.contains(a)) a.remove(); }, 9000);
  }
  function poll() {
    fetch("/social/status", { headers: { "Accept": "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        setBadges(alertBadges, d.alerts || 0);
        setBadges(chatBadges, d.unread || 0);
        var latest = d.latest || null;
        if (!primed) {
          primed = true;
          if (latest && !lastId) lastId = latest.id;
        }
        if (latest && latest.id > lastId) {
          lastId = latest.id;
          try { sessionStorage.setItem("chatToastLast", String(lastId)); } catch (e) {}
          showToast(latest);
        }
      })
      .catch(function () {});
  }
  poll();
  setInterval(poll, 8000);
})();
