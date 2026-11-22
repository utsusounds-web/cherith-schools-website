// Admin writing tools: formatting toolbar and banner photo filters.
(function () {
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }
  function escapeHtml(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }
  function looksHtml(v) { return /<(p|br|strong|b|em|i|u|s|h2|h3|h4|ul|ol|li|blockquote|a|span|div)\b/i.test(v || ""); }

  // ---------------------------------------------------------------- editor
  var TOOLBAR =
    '<div class="richtool" role="toolbar" aria-label="Text formatting">' +
    '<button type="button" data-cmd="bold" title="Bold"><b>B</b></button>' +
    '<button type="button" data-cmd="italic" title="Italic"><i>I</i></button>' +
    '<button type="button" data-cmd="underline" title="Underline"><u>U</u></button>' +
    '<button type="button" data-cmd="strikeThrough" title="Strike through"><s>S</s></button>' +
    '<span class="rsep"></span>' +
    '<select data-block aria-label="Text style">' +
    '<option value="p">Normal text</option><option value="h2">Large heading</option>' +
    '<option value="h3">Small heading</option><option value="blockquote">Quote</option></select>' +
    '<select data-size aria-label="Text size"><option value="">Size</option>' +
    '<option value="0.85em">Small</option><option value="1.15em">Medium</option>' +
    '<option value="1.4em">Large</option><option value="1.8em">Extra large</option></select>' +
    '<label class="rcol" title="Text colour">A<input type="color" data-colour="color" value="#1d2433" aria-label="Text colour"></label>' +
    '<label class="rcol mark" title="Highlight colour">H<input type="color" data-colour="backgroundColor" value="#fff3a8" aria-label="Highlight colour"></label>' +
    '<span class="rsep"></span>' +
    '<button type="button" data-cmd="insertUnorderedList" title="Bullet list">&#8226; List</button>' +
    '<button type="button" data-cmd="insertOrderedList" title="Numbered list">1. List</button>' +
    '<button type="button" data-cmd="justifyLeft" title="Align left">&#8676;</button>' +
    '<button type="button" data-cmd="justifyCenter" title="Centre">&#8596;</button>' +
    '<button type="button" data-cmd="justifyRight" title="Align right">&#8677;</button>' +
    '<button type="button" data-link title="Add a link">Link</button>' +
    '<button type="button" data-cmd="unlink" title="Remove link">Unlink</button>' +
    '<button type="button" data-cmd="removeFormat" title="Clear formatting">Clear</button>' +
    '<button type="button" data-cmd="undo" title="Undo">Undo</button>' +
    '<button type="button" data-cmd="redo" title="Redo">Redo</button>' +
    '</div>';

  function setupEditor(area) {
    var wrap = document.createElement("div");
    wrap.className = "richwrap";
    area.parentNode.insertBefore(wrap, area);
    wrap.innerHTML = TOOLBAR;
    var box = document.createElement("div");
    box.className = "richbox";
    box.contentEditable = "true";
    box.setAttribute("role", "textbox");
    box.setAttribute("aria-multiline", "true");
    box.setAttribute("aria-label", area.getAttribute("aria-label") || "Formatted text");
    wrap.appendChild(box);
    wrap.appendChild(area);
    area.classList.add("richsource");

    var v = area.value || "";
    box.innerHTML = looksHtml(v) ? v : escapeHtml(v).replace(/\n/g, "<br>");

    function sync() { area.value = box.innerHTML; }
    function run(cmd, value) { box.focus(); document.execCommand(cmd, false, value || null); sync(); }

    function wrapStyle(prop, value) {
      box.focus();
      var sel = window.getSelection();
      if (!sel || !sel.rangeCount || sel.isCollapsed) return;
      var range = sel.getRangeAt(0), span = document.createElement("span");
      span.style[prop] = value;
      try { range.surroundContents(span); }
      catch (e) { span.appendChild(range.extractContents()); range.insertNode(span); }
      sel.removeAllRanges();
      var back = document.createRange();
      back.selectNodeContents(span);
      sel.addRange(back);
      sync();
    }

    var tool = wrap.querySelector(".richtool");
    tool.addEventListener("mousedown", function (e) {
      if (e.target.closest("button")) e.preventDefault();
    });
    tool.addEventListener("click", function (e) {
      var b = e.target.closest("button");
      if (!b) return;
      if (b.hasAttribute("data-link")) {
        var sel = window.getSelection();
        var text = sel && sel.rangeCount ? String(sel).trim() : "";
        var url = window.prompt("Web address (start with https://, /, mailto: or tel:)", "https://");
        if (!url || !/^(https?:\/\/|mailto:|tel:|\/|#)/i.test(url)) return;
        if (!text) { run("insertText", url); return; }
        run("createLink", url);
      } else if (b.hasAttribute("data-cmd")) {
        run(b.getAttribute("data-cmd"));
      }
    });
    tool.querySelector("[data-block]").addEventListener("change", function () {
      run("formatBlock", this.value);
    });
    tool.querySelector("[data-size]").addEventListener("change", function () {
      if (this.value) wrapStyle("fontSize", this.value);
    });
    each(tool.querySelectorAll("[data-colour]"), function (input) {
      input.addEventListener("change", function () { wrapStyle(this.getAttribute("data-colour"), this.value); });
    });
    box.addEventListener("input", sync);
    box.addEventListener("blur", sync);

    var form = area.closest("form");
    if (form) form.addEventListener("submit", sync);
  }

  // ---------------------------------------------------------------- banner filters
  function setupFilters() {
    var inputs = document.querySelectorAll("[data-photo-filter]");
    if (!inputs.length) return;
    function build() {
      var byName = {};
      each(inputs, function (i) {
        byName[i.getAttribute("data-photo-filter")] = i.value;
        var out = i.parentNode.querySelector("output");
        if (out) out.textContent = i.value + "%";
      });
      var css = "brightness(" + (byName.brightness || 100) + "%) contrast(" + (byName.contrast || 100) +
        "%) saturate(" + (byName.saturation || 100) + "%)";
      each(document.querySelectorAll(".formbox img.thumb, .formbox img.preview"), function (img) { img.style.filter = css; });
    }
    each(inputs, function (i) { i.addEventListener("input", build); });
    build();

    var file = document.querySelector('.formbox input[type="file"][accept*="image"]');
    if (file) file.addEventListener("change", function () {
      if (!this.files || !this.files[0]) return;
      var img = document.querySelector(".formbox img.preview");
      if (!img) {
        img = document.createElement("img");
        img.className = "thumb preview";
        img.alt = "New picture preview";
        this.parentNode.insertBefore(img, this);
      }
      img.src = URL.createObjectURL(this.files[0]);
      build();
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    each(document.querySelectorAll("textarea[data-rich]"), setupEditor);
    setupFilters();
  });
})();
