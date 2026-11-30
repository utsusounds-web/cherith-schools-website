// Communication & Media Centre: composer, message polling, incoming-call
// notices, call status and the optional LiveKit room.
(function () {
  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }
  function paintReactions(node, list, mine) {
    var box = node.querySelector(".reactions");
    if (!box) return;
    box.innerHTML = (list || []).map(function (r) {
      return '<span class="pill' + (r.reaction === mine ? " mine" : "") + '">' +
        r.reaction.charAt(0).toUpperCase() + r.reaction.slice(1) + " " + r.count + "</span>";
    }).join("");
  }
  // Compose: show only the pane for the chosen conversation type.
  document.querySelectorAll("[data-compose]").forEach(function (form) {
    var radios = form.querySelectorAll("[data-compose-kind]");
    function apply() {
      var kind = "direct";
      radios.forEach(function (r) { if (r.checked) kind = r.value; });
      form.querySelectorAll("[data-pane]").forEach(function (pane) {
        var on = pane.getAttribute("data-pane") === kind;
        pane.hidden = !on;
        pane.querySelectorAll("input,select,textarea").forEach(function (el) {
          if (el.type === "radio" || el.type === "hidden") return;
          el.disabled = !on;
        });
      });
    }
    radios.forEach(function (r) { r.addEventListener("change", apply); });
    apply();
  });

  // Message polling: append new messages, typing row, reaction pills and seen ticks.
  (function () {
    var chat = document.querySelector("[data-thread][data-poll]");
    if (!chat) return;
    var log = chat.querySelector("#chatlog");
    var url = chat.getAttribute("data-poll");
    var me = chat.getAttribute("data-me") || "";
    var typingRow = chat.querySelector("[data-typingrow]");
    function esc(value) {
      var d = document.createElement("div");
      d.textContent = value == null ? "" : String(value);
      return d.innerHTML;
    }
    function lastId() {
      var rows = log.querySelectorAll("[data-msg-id]");
      if (!rows.length) return 0;
      return parseInt(rows[rows.length - 1].getAttribute("data-msg-id"), 10) || 0;
    }
    function scroll() { log.scrollTop = log.scrollHeight; }
    function append(m) {
      if (chat.querySelector('[data-msg-id="' + m.id + '"]')) return;
      var empty = log.querySelector(".empty");
      if (empty) empty.remove();
      var row = document.createElement("div");
      var mineMsg = me === m.sender_kind + ":" + m.sender_id;
      row.className = "chatmsg" + (mineMsg ? " me" : "");
      row.setAttribute("data-msg-id", m.id);
      var when = (m.created || "").replace("T", " ").slice(0, 16);
      var reply = m.reply_name ? '<blockquote class="replyquote"><strong>' + esc(m.reply_name) +
        "</strong>" + esc((m.reply_body || "").slice(0, 120)) + "</blockquote>" : "";
      var media = m.media_id ? '<span class="attachment"><span class="fileicon">▤</span><span>' +
        esc(m.media_title || "Attachment") + "<small>open from the message</small></span></span>" : "";
      row.innerHTML = '<span class="avatar">' + esc((m.sender_name || "?").slice(0, 1).toUpperCase()) + "</span>" +
        '<div class="bubble"><span class="who">' + esc(m.sender_name) + "<time>" + esc(when) + "</time></span>" +
        reply + (m.body ? "<p>" + esc(m.body).replace(/\n/g, "<br>") + "</p>" : "") + media +
        '<div class="reactions"></div>' +
        (mineMsg ? '<span class="ticks" title="Sent">✓</span>' : "") + "</div>";
      log.appendChild(row);
    }
    function applyCards(cards) {
      if (!cards) return;
      Object.keys(cards).forEach(function (id) {
        var node = chat.querySelector('[data-msg-id="' + id + '"]');
        if (!node) return;
        paintReactions(node, cards[id].reactions, cards[id].mine);
        var tick = node.querySelector(".ticks");
        if (tick) {
          tick.classList.toggle("seen", !!cards[id].seen);
          tick.textContent = cards[id].seen ? "✓✓" : "✓";
          tick.title = cards[id].seen ? "Seen" : "Sent";
        }
      });
    }
    var busy = false;
    function poll() {
      if (busy || document.hidden) return;
      busy = true;
      fetch(url + "?after=" + lastId(), { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          busy = false;
          if (!data) return;
          applyCards(data.cards);
          if (data.messages && data.messages.length) {
            data.messages.forEach(append);
            scroll();
          }
          if (typingRow) {
            var names = data.typing || [];
            typingRow.hidden = !names.length;
            typingRow.textContent = names.length
              ? names.join(", ") + (names.length === 1 ? " is typing…" : " are typing…") : "";
          }
        })
        .catch(function () { busy = false; });
    }
    scroll();
    setInterval(poll, 5000);
  })();

  // Incoming call notice for staff and family pages.
  (function () {
    var toast = document.getElementById("calltoast");
    if (!toast) return;
    var url = toast.getAttribute("data-ping");
    if (!url) return;
    var csrf = toast.getAttribute("data-csrf") || "";
    var shown = null;
    function form(action, text, cls) {
      var f = document.createElement("form");
      f.method = "post";
      f.action = action;
      var i = document.createElement("input");
      i.type = "hidden"; i.name = "csrf_token"; i.value = csrf;
      var b = document.createElement("button");
      b.className = "btn small inline" + (cls ? " " + cls : "");
      b.textContent = text;
      f.appendChild(i); f.appendChild(b);
      return f;
    }
    function hide() { toast.hidden = true; toast.innerHTML = ""; shown = null; }
    function show(call) {
      if (shown === call.session_id) return;
      shown = call.session_id;
      toast.innerHTML = "";
      var row = document.createElement("div");
      row.className = "toastrow";
      var label = document.createElement("div");
      label.innerHTML = '<span class="dotlive"></span><strong></strong> is calling you';
      label.querySelector("strong").textContent = call.caller;
      var acts = document.createElement("div");
      acts.className = "toastacts";
      acts.appendChild(form(call.accept, "Answer", ""));
      acts.appendChild(form(call.decline, "Decline", "ghostdark"));
      row.appendChild(label); row.appendChild(acts);
      toast.appendChild(row);
      toast.hidden = false;
    }
    function poll() {
      if (document.hidden) return;
      if (/\/calls\/\d+/.test(location.pathname)) return;
      fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (!data || !data.incoming || !data.incoming.length) { if (shown) hide(); return; }
          show(data.incoming[0]);
        })
        .catch(function () {});
    }
    setTimeout(poll, 1500);
    setInterval(poll, 15000);
  })();

  // A ringing call page checks whether the call was answered, declined or missed.
  (function () {
    var box = document.querySelector("[data-callpoll]");
    if (!box) return;
    var url = box.getAttribute("data-callpoll");
    var state = box.getAttribute("data-callstate");
    var busy = false;
    function poll() {
      if (busy || document.hidden) return;
      busy = true;
      fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) {
          busy = false;
          if (!d) return;
          var ended = ["declined", "missed", "completed"].indexOf(d.state) !== -1;
          if (state === "ringing" && (d.session === "live" || ended)) location.reload();
          else if (state === "live" && d.session !== "live") location.reload();
        })
        .catch(function () { busy = false; });
    }
    setInterval(poll, 3000);
  })();

  // LiveKit room. Jitsi runs inside its own iframe and needs no script here.
  (function () {
    var box = document.querySelector('[data-room-provider="livekit"]');
    if (!box) return;
    var server = box.getAttribute("data-room-server");
    var token = box.getAttribute("data-room-token");
    var presenter = box.getAttribute("data-room-presenter") === "1";
    var screenAllowed = box.getAttribute("data-room-screen") === "1";
    var grid = box.querySelector("[data-lk-grid]");
    var stateEl = box.querySelector("[data-lk-state]");
    var localTile = box.querySelector("[data-lk-local]");
    var localVideo = localTile ? localTile.querySelector("video") : null;
    var qualityEl = box.querySelector("[data-lk-quality]");
    var countEl = box.querySelector("[data-lk-count]");
    var micOn = true, camOn = true, sink = "";

    function fail(message) {
      if (stateEl) { stateEl.textContent = message; stateEl.className = "lkstate error"; }
    }
    function setSink(id) {
      sink = id || "";
      grid.querySelectorAll("audio").forEach(function (a) {
        if (a.setSinkId && sink) a.setSinkId(sink).catch(function () {});
      });
    }
    function load(cb) {
      if (window.LivekitClient) { cb(); return; }
      var s = document.createElement("script");
      s.src = "https://cdn.jsdelivr.net/npm/livekit-client/dist/livekit-client.umd.min.js";
      s.onload = cb;
      s.onerror = function () { fail("The room library could not load. Check the internet connection and refresh."); };
      document.head.appendChild(s);
    }
    if (!server || !token) { fail("This room has no access token. Ask the host to open it again."); return; }
    load(function () {
      var L = window.LivekitClient;
      var room = new L.Room({ adaptiveStream: true, dynacast: true });
      function tileFor(participant) {
        var id = "p-" + String(participant.identity).replace(/[^a-zA-Z0-9_-]/g, "");
        var tile = grid.querySelector('[data-pid="' + id + '"]');
        if (!tile) {
          tile = document.createElement("div");
          tile.className = "lk-tile";
          tile.setAttribute("data-pid", id);
          tile.innerHTML = '<video autoplay playsinline></video><span class="lk-name"></span>';
          tile.querySelector(".lk-name").textContent = participant.name || participant.identity;
          grid.appendChild(tile);
        }
        return tile;
      }
      function attach(track, participant) {
        if (!participant || participant === room.localParticipant) return;
        var tile = tileFor(participant);
        if (track.kind === "video") {
          var video = tile.querySelector("video");
          track.attach(video);
          if (video.play) video.play().catch(function () {});
        } else if (track.kind === "audio") {
          var audio = track.attach();
          audio.autoplay = true;
          if (sink && audio.setSinkId) audio.setSinkId(sink).catch(function () {});
          tile.appendChild(audio);
        }
      }
      function count() {
        if (countEl) countEl.textContent = (room.remoteParticipants.size + 1) + " in the room";
      }
      room.on(L.RoomEvent.TrackSubscribed, function (track, pub, participant) { attach(track, participant); });
      room.on(L.RoomEvent.TrackUnsubscribed, function (track) { if (track.detach) track.detach().forEach(function (el) { el.remove(); }); });
      room.on(L.RoomEvent.ParticipantConnected, count);
      room.on(L.RoomEvent.ParticipantDisconnected, function (participant) {
        var tile = grid.querySelector('[data-pid="p-' + String(participant.identity).replace(/[^a-zA-Z0-9_-]/g, "") + '"]');
        if (tile) tile.remove();
        count();
      });
      room.on(L.RoomEvent.ConnectionQualityChanged, function (quality, participant) {
        if (!qualityEl || participant !== room.localParticipant) return;
        var names = ["lost", "poor", "good", "excellent"];
        qualityEl.textContent = "Connection: " + (names[quality] || "—");
      });
      room.on(L.RoomEvent.Disconnected, function () { fail("The room was closed. Refresh the page to rejoin if the session is still live."); });
      room.connect(server, token).then(function () {
        if (stateEl) { stateEl.textContent = ""; stateEl.hidden = true; }
        count();
        if (!presenter) return;
        room.localParticipant.setMicrophoneEnabled(true).catch(function () {
          fail("Microphone permission was blocked. Allow it in the browser and refresh.");
        });
        room.localParticipant.setCameraEnabled(true).then(function (pub) {
          if (pub && pub.track && localVideo) {
            pub.track.attach(localVideo);
            if (localVideo.play) localVideo.play().catch(function () {});
            localTile.hidden = false;
          }
        }).catch(function () {
          fail("Camera permission was blocked. Allow it in the browser and refresh.");
        });
      }).catch(function (err) {
        fail("Could not join the secure room. " + (err && err.message ? err.message : "Ask the host to check the provider settings."));
      });

      box.querySelectorAll("[data-lk]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var what = btn.getAttribute("data-lk");
          if (what === "mic") {
            micOn = !micOn;
            room.localParticipant.setMicrophoneEnabled(micOn).catch(function () {});
            btn.setAttribute("aria-pressed", micOn ? "true" : "false");
            btn.textContent = micOn ? "Mute microphone" : "Unmute microphone";
          } else if (what === "cam") {
            camOn = !camOn;
            room.localParticipant.setCameraEnabled(camOn).then(function (pub) {
              if (camOn && pub && pub.track && localVideo) { pub.track.attach(localVideo); localVideo.play().catch(function () {}); }
              if (localTile) localTile.hidden = !camOn;
            }).catch(function () {});
            btn.setAttribute("aria-pressed", camOn ? "true" : "false");
            btn.textContent = camOn ? "Camera off" : "Camera on";
          } else if (what === "screen" && screenAllowed) {
            var share = btn.getAttribute("aria-pressed") !== "true";
            room.localParticipant.setScreenShareEnabled(share).then(function () {
              btn.setAttribute("aria-pressed", share ? "true" : "false");
              btn.textContent = share ? "Stop sharing" : "Share screen";
            }).catch(function () {});
          }
        });
      });

      var speaker = box.querySelector("[data-lk-speaker]");
      if (speaker && navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
        navigator.mediaDevices.enumerateDevices().then(function (devices) {
          devices.filter(function (d) { return d.kind === "audiooutput"; }).forEach(function (d, n) {
            var o = document.createElement("option");
            o.value = d.deviceId;
            o.textContent = d.label || "Speaker " + (n + 1);
            speaker.appendChild(o);
          });
        }).catch(function () {});
        speaker.addEventListener("change", function () { setSink(speaker.value); });
      }
    });
  })();

  // Message actions: react, reply, edit, unsend and pin.
  (function () {
    var chat = document.querySelector("[data-thread][data-poll]");
    if (!chat) return;
    var tid = chat.getAttribute("data-tid");
    if (!tid) return;
    var csrf = csrfToken();
    var replyInput = chat.querySelector('input[name="reply_to"]');
    var replyBar = chat.querySelector(".replybar");
    var area = chat.querySelector("textarea[name=body]");
    function send(path, params) {
      var body = new URLSearchParams();
      body.set("csrf_token", csrf);
      Object.keys(params).forEach(function (key) { body.set(key, params[key]); });
      return fetch("/chat/" + tid + "/" + path, {
        method: "POST", credentials: "same-origin",
        headers: { "X-CSRFToken": csrf, "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString()
      });
    }
    chat.addEventListener("click", function (event) {
      var btn = event.target.closest("button");
      if (!btn) return;
      var node = btn.closest("[data-msg-id]");
      if (btn.hasAttribute("data-react") && node) {
        var msgId = node.getAttribute("data-msg-id");
        send("react", { message_id: msgId, reaction: btn.getAttribute("data-react") })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (data) {
            if (!data) return;
            var list = Object.keys(data.counts).map(function (k) { return { reaction: k, count: data.counts[k] }; });
            paintReactions(node, list, data.mine);
          }).catch(function () {});
      } else if (btn.hasAttribute("data-reply")) {
        if (replyInput) replyInput.value = btn.getAttribute("data-reply");
        if (replyBar) {
          replyBar.querySelector("span").textContent = "Replying to " + btn.getAttribute("data-reply-name");
          replyBar.hidden = false;
        }
        if (area) area.focus();
      } else if (btn.hasAttribute("data-reply-clear")) {
        if (replyInput) replyInput.value = "";
        if (replyBar) replyBar.hidden = true;
      } else if (btn.hasAttribute("data-edit")) {
        var id = btn.getAttribute("data-edit");
        var paragraph = node ? node.querySelector("p") : null;
        var current = paragraph ? paragraph.textContent : "";
        var updated = window.prompt("Edit your message", current);
        if (updated && updated.trim() && updated.trim() !== current) {
          send("edit", { message_id: id, body: updated.trim() })
            .then(function (r) { if (r.ok) location.reload(); }).catch(function () {});
        }
      } else if (btn.hasAttribute("data-unsend")) {
        if (!window.confirm("Remove this message for everyone?")) return;
        send("unsend", { message_id: btn.getAttribute("data-unsend") })
          .then(function (r) { if (r.ok) location.reload(); }).catch(function () {});
      } else if (btn.hasAttribute("data-pin")) {
        send("pin", { message_id: btn.getAttribute("data-pin") })
          .then(function (r) { if (r.ok) location.reload(); }).catch(function () {});
      }
    });
  })();

  // Typing beacon: tells the server you are writing, if your settings allow it.
  (function () {
    var chat = document.querySelector("[data-thread][data-poll]");
    if (!chat) return;
    var endpoint = chat.getAttribute("data-typing");
    var tid = chat.getAttribute("data-tid");
    var area = chat.querySelector("textarea[name=body]");
    if (!endpoint || !tid || !area) return;
    var csrf = csrfToken();
    var lastSent = 0;
    area.addEventListener("input", function () {
      var now = Date.now();
      if (now - lastSent < 2500) return;
      lastSent = now;
      var body = new URLSearchParams();
      body.set("thread_id", tid);
      body.set("csrf_token", csrf);
      fetch(endpoint, {
        method: "POST", credentials: "same-origin",
        headers: { "X-CSRFToken": csrf, "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString()
      }).catch(function () {});
    });
  })();

  // In-chat search: show matching messages under the chat header.
  (function () {
    var form = document.querySelector(".chatsearch");
    var box = document.querySelector(".searchresults");
    if (!form || !box) return;
    var input = form.querySelector("input");
    var timer;
    input.addEventListener("input", function () {
      clearTimeout(timer);
      var query = input.value.trim();
      if (query.length < 2) { box.hidden = true; box.innerHTML = ""; return; }
      timer = setTimeout(function () {
        fetch(form.getAttribute("data-search") + "?q=" + encodeURIComponent(query),
              { credentials: "same-origin", headers: { Accept: "application/json" } })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (data) {
            var results = (data && data.results) || [];
            box.innerHTML = "";
            if (!results.length) {
              var none = document.createElement("p");
              none.textContent = "No matches in this chat.";
              box.appendChild(none);
            }
            results.forEach(function (m) {
              var row = document.createElement("div");
              var who = document.createElement("strong");
              who.textContent = m.sender_name + " · " + (m.created || "").slice(0, 10);
              var text = document.createElement("span");
              text.textContent = m.body;
              row.appendChild(who); row.appendChild(text);
              box.appendChild(row);
            });
            box.hidden = false;
          }).catch(function () {});
      }, 250);
    });
  })();

  // Presence heartbeat: keeps you "online" while any portal page is open.
  (function () {
    if (!document.querySelector(".studwrap, .familywrap, .adminbody")) return;
    function beat() {
      if (document.hidden) return;
      fetch("/social/status", { credentials: "same-origin", headers: { Accept: "application/json" } })
        .catch(function () {});
    }
    setTimeout(beat, 1200);
    setInterval(beat, 60000);
  })();
})();