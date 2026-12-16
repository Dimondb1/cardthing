// Ways in besides typing, on every page. The owner, 14 Nov 2026: "add a microphone option as it could take a while, and
// upload a shopping list photo", then "make sure on all search boxes we have voice or image search". Everything here
// only speeds things up: without script the boxes are typed in, the photo is a plain file field, and the forms send.
(function () {
  "use strict";

  // Speak instead of typing: the browser's own speech to text writes what is said into the box, after anything
  // already there. The button shows only where the browser can do it, and RipRaptor only ever receives the words. On
  // Ask Rip's boxes the words wait to be checked and sent, since a question counts; in a search box
  // (data-voice-submit) the search runs as soon as words are heard. A button with its words in aria-label (an icon
  // alone) swaps them for Stop listening while it listens. ask.js swaps in a fresh Ask Rip box after each answer and
  // calls window.ripVoice on it, so its microphone works too.
  //
  // Every step shows (the owner, 14 Nov 2026: "If nothing visible happens, they assume it's broken and try again"):
  // the button turns solid orange and pulses the moment it is tapped, and the box says Listening; the words appear
  // as they are heard; listening stops about a second after the talking does (QUIET_MS), not when the phone gives up;
  // then the box says Searching for what was heard, with a spinner, and the microphone is locked until the page comes.
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  // A box that grows with its words (the owner, 14 Nov 2026: "As the words are captured the text box should expand as
  // more words fill it until the message exceeds an acceptable length"). A textarea grows itself, to the height its
  // CSS allows, then scrolls; a one-line box shows the words heard in a panel over itself that grows the same way, to
  // about four lines, keeping the latest words in view (.voice-words).
  var grow = function (field) {
    if (field.tagName !== "TEXTAREA") return;
    field.style.height = "auto";
    if (!field.scrollHeight) return;   // a hidden box measures 0: left to its rows
    field.style.height = field.scrollHeight + "px";
    // A scrollbar only once the words pass the tallest the box may be: never beside a box that shows them all.
    field.style.overflowY = field.scrollHeight > field.clientHeight + 1 ? "auto" : "hidden";
  };
  var shown = function (field, text, busy) {
    if (field.tagName === "TEXTAREA") { grow(field); return; }
    var holder = field.parentElement;
    var panel = holder.querySelector(":scope > .voice-words");
    if (!panel) {
      panel = document.createElement("div");
      panel.className = "voice-words";
      panel.setAttribute("aria-hidden", "true");
      holder.appendChild(panel);
    }
    panel.textContent = text || "";
    panel.classList.toggle("is-busy", !!busy);
    holder.classList.toggle("is-voicing", !!text);
  };
  Array.prototype.forEach.call(document.querySelectorAll("textarea[data-grow]"), function (field) {
    field.addEventListener("input", function () { grow(field); });
  });
  var QUIET_MS = 1000;     // stop this long after the last word heard
  var NOTHING_MS = 8000;   // and give up this long after tapping when nothing at all is heard
  var wire = function (root) {
    if (!Recognition) return;
    Array.prototype.forEach.call(root.querySelectorAll("[data-voice]"), function (button) {
      var field = document.getElementById(button.getAttribute("data-voice"));
      if (!field || button.hasAttribute("data-voice-ready")) return;
      button.setAttribute("data-voice-ready", "");
      var form = button.closest("form");
      var status = form && form.querySelector("[data-voice-status]");
      var label = button.querySelector("[data-voice-label]");
      var idle = label ? label.textContent : button.getAttribute("aria-label");
      var hint = field.getAttribute("placeholder") || "";
      var name = function (words) {
        if (label) label.textContent = words;
        else button.setAttribute("aria-label", words);
      };
      var listening = null;
      // What the microphone is doing, for whatever holds it (the Ask popup's listening view): listening, searching or
      // rest, with the line the box shows.
      var tell = function (state, line) {
        button.dispatchEvent(new CustomEvent("ripvoice", { bubbles: true, detail: { state: state, line: line || "" } }));
      };
      var say = function (text) {
        if (!status) return;
        status.textContent = text || "";
        status.hidden = !text;
      };
      var rest = function () {
        button.classList.remove("is-listening");
        if (form) form.classList.remove("is-listening");
        name(idle);
        field.setAttribute("placeholder", hint);
        if (!form || !form.classList.contains("is-searching")) shown(field, "");
        tell("rest");
      };
      var searching = function (words) {
        // Locked until the next page: no second search half way through this one.
        rest();
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        if (form) form.classList.add("is-searching");
        var line = (button.getAttribute("data-voice-searching") || "").replace("{words}", words);
        if (field.tagName === "TEXTAREA") {
          field.value = words;   // a growing box keeps the words; the spinner beside it says Rip is on it
          grow(field);
        } else {
          field.value = "";
          field.setAttribute("placeholder", line);
          shown(field, line, true);
        }
        field.readOnly = true;
        say(line);
        tell("searching", line);
      };
      // Coming back to the page (the back button keeps it as it was), or the Ask popup answering in place (ripdone):
      // ready again.
      var ready = function () {
        button.disabled = false;
        button.removeAttribute("aria-busy");
        if (form) form.classList.remove("is-searching");
        field.readOnly = false;
        rest();
        shown(field, "");
      };
      window.addEventListener("pageshow", ready);
      if (form) form.addEventListener("ripdone", ready);
      button.hidden = false;
      button.addEventListener("click", function () {
        if (listening) { listening.stop(); return; }
        var submits = button.hasAttribute("data-voice-submit");
        var before = submits ? "" : field.value.replace(/\s+$/, "");
        var limit = parseInt(field.getAttribute("maxlength"), 10) || 300;
        var heard = false;
        var failed = false;
        var message = "";
        var quiet = null;
        var recognition = new Recognition();
        var stop = function () {
          clearTimeout(quiet);
          if (listening === recognition) recognition.stop();
        };
        recognition.lang = document.documentElement.lang || "en-GB";
        recognition.interimResults = true;
        recognition.maxAlternatives = 1;
        recognition.onresult = function (event) {
          var words = "";
          for (var i = 0; i < event.results.length; i += 1) words += event.results[i][0].transcript;
          words = words.trim();
          if (!words) return;
          heard = true;
          field.value = ((before ? before + " " : "") + words).slice(0, limit);
          shown(field, field.value);
          clearTimeout(quiet);
          quiet = setTimeout(stop, QUIET_MS);
        };
        recognition.onspeechend = stop;
        recognition.onerror = function (event) {
          failed = true;
          if (event.error === "not-allowed" || event.error === "service-not-allowed") message = button.getAttribute("data-voice-denied");
          else if (event.error !== "aborted") message = button.getAttribute("data-voice-unheard");
        };
        recognition.onend = function () {
          clearTimeout(quiet);
          clearTimeout(nothing);
          listening = null;
          rest();
          if (!heard && !failed) message = button.getAttribute("data-voice-unheard");
          if (!heard) {
            // Said where the eye already is: in the box, as well as the line under it.
            say(message);
            if (message && submits) field.setAttribute("placeholder", message);
            return;
          }
          if (!(submits && form)) {
            field.dispatchEvent(new Event("input", { bubbles: true }));
            return;
          }
          var words = field.value.trim();
          searching(words);
          // A search box sends what was heard to Rip (data-voice-ai), who knows the site's sets and so what a
          // misheard word meant; his page falls back to the plain search on its own.
          var ai = button.getAttribute("data-voice-ai");
          if (ai) {
            var query = new URLSearchParams();
            query.set("q", words);
            var game = form.querySelector("input[name=game]");
            if (game && game.value) query.set("game", game.value);
            // The Ask popup answers in place (ripask), so Rip's reply to small talk shows there.
            if (!form.dispatchEvent(new CustomEvent("ripask", { cancelable: true, detail: { query: query } }))) return;
            window.location.href = ai + "?" + query.toString();
          } else {
            field.readOnly = false;
            field.value = words;
            if (form.requestSubmit) form.requestSubmit();
            else form.submit();
          }
        };
        // Shown at once, before the browser has even asked for the microphone.
        say("");
        button.classList.add("is-listening");
        if (form && submits) form.classList.add("is-listening");
        name(button.getAttribute("data-voice-stop"));
        if (submits) field.value = "";
        if (button.getAttribute("data-voice-listening")) field.setAttribute("placeholder", button.getAttribute("data-voice-listening"));
        tell("listening");
        var nothing = setTimeout(function () { if (!heard) stop(); }, NOTHING_MS);
        try { recognition.start(); } catch (error) {
          clearTimeout(nothing);
          rest();
          say(button.getAttribute("data-voice-unheard"));
          return;
        }
        listening = recognition;
      });
    });
  };
  wire(document);
  window.ripVoice = wire;

  // Ask Rip, over the page (the owner, 14 Nov 2026: the header's Ask "should no longer navigate to a page it should
  // act as a toggle ... blurs the current page and then presents the user with the search box"). The Ask button
  // opens and closes it; so do Close, a tap on the blurred page, Escape, and on a phone a swipe down on its top. The
  // header stays sharp above the blur, so Ask can be tapped again. Without script Ask is a link to the Find page.
  var sheet = document.querySelector("[data-ask-sheet]");
  var opener = document.querySelector("[data-ask-open]");
  if (sheet && opener) {
    var panel = sheet.querySelector("[data-ask-panel]");
    var head = document.querySelector(".masthead");
    var title = sheet.querySelector("[data-ask-title]");
    var sub = sheet.querySelector("[data-ask-sub]");
    var listen = sheet.querySelector("[data-ask-listen]");
    var views = sheet.querySelectorAll("[data-ask-view]");
    var productView = sheet.querySelector('[data-ask-view="product"]');
    var allView = sheet.querySelector('[data-ask-view="all"]');
    var sheetForm = sheet.querySelector("[data-ask-sheet-form]");
    var box = sheetForm.querySelector("textarea");
    var firstTitle = title.textContent;
    // Rip over the popup (rip_bot.html) moves as he does in the Ask Rip box: idle while he waits, leaning in while
    // something is typed or said, thinking while it is looked for (site.css, data-mood).
    var mood = function (name) { panel.setAttribute("data-mood", name); };
    // Examples take turns in the empty box (the owner, 15 Nov 2026: "an example query in the search box maybe
    // circulate 5 different ones"), a few seconds each, never over the microphone's own words or what is typed.
    var EXAMPLE_MS = 3500;
    var examples = Array.prototype.map.call(sheet.querySelectorAll("[data-ask-examples] li"), function (item) {
      return item.textContent;
    });
    var tryLine = box.getAttribute("data-try") || "{example}";
    var restingHint = box.getAttribute("placeholder");
    var turn = 0;
    var turning = null;
    // An example is shown only if it fits the box on one line, measured in the box's own type (the owner, 15 Nov
    // 2026, of one that wrapped and was cut off: "the text isn't fitting in the box"): with "Try:" before it where
    // there is room, alone where there is not, and passed over if even that is too long for this screen.
    var ruler = null;
    var fits = function (words) {
      var style = window.getComputedStyle(box);
      ruler = ruler || document.createElement("canvas").getContext("2d");
      ruler.font = [style.fontStyle, style.fontWeight, style.fontSize, style.fontFamily].join(" ");
      return ruler.measureText(words).width <= box.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    };
    var nextExample = function () {
      if (!examples.length || box.value || sheetForm.classList.contains("is-listening")
          || sheetForm.classList.contains("is-searching")) return;
      for (var tried = 0; tried < examples.length; tried += 1) {
        var example = examples[turn % examples.length];
        turn += 1;
        var line = tryLine.replace("{example}", example);
        if (!fits(line)) line = example;
        if (fits(line)) {
          box.setAttribute("placeholder", line);
          return;
        }
      }
      box.setAttribute("placeholder", restingHint);
    };
    var startExamples = function () {
      clearInterval(turning);
      if (examples.length) turning = setInterval(nextExample, EXAMPLE_MS);
    };
    var stopExamples = function () {
      clearInterval(turning);
      turning = null;
      if (!sheetForm.classList.contains("is-listening") && !sheetForm.classList.contains("is-searching")) {
        box.setAttribute("placeholder", restingHint);
      }
    };
    var show = function (view) {
      Array.prototype.forEach.call(views, function (each) { each.hidden = each !== view; });
      title.textContent = view === allView ? title.getAttribute("data-title-all") : firstTitle;
    };
    // The suggested searches start as the popup opens (the owner, 14 Nov 2026: "a delay happened and I felt unsure
    // what was happening"): Chrome renders them in the background (speculation rules, as base.html does for other
    // links), another browser fetches them, so a tap shows them at once. Once a page, never on Save-Data. They are
    // marked from=ask, and a page fetched ahead counts as a view only once it is shown (site.js), so nothing is
    // counted that nobody opened.
    var ahead = false;
    var startEarly = function () {
      if (ahead) return;
      ahead = true;
      if (navigator.connection && navigator.connection.saveData) return;
      var urls = Array.prototype.map.call(sheet.querySelectorAll("[data-ask-ahead]"), function (link) { return link.href; });
      if (!urls.length) return;
      if (window.HTMLScriptElement && HTMLScriptElement.supports && HTMLScriptElement.supports("speculationrules")) {
        var rules = document.createElement("script");
        rules.type = "speculationrules";
        var own = document.querySelector("script[nonce]");
        if (own) rules.nonce = own.nonce;   // the page's own, which its content security policy asks for
        rules.textContent = JSON.stringify({ prerender: [{ source: "list", urls: urls, eagerness: "immediate" }] });
        document.head.appendChild(rules);
      } else {
        urls.forEach(function (url) {
          var hint = document.createElement("link");
          hint.rel = "prefetch";
          hint.href = url;
          document.head.appendChild(hint);
        });
      }
    };
    // Beside the page on a wide screen (the owner, 26 Nov 2026: "an integrated desktop shopping assistant ... Remember
    // the user's open or closed preference"): from 80rem Ask and the cross open and close it there, the page keeps its
    // place and nothing is blurred; the choice is kept in this browser (ripraptor.rip) and theme_head.html puts it on
    // <html> before the first paint. Narrower, it is the popup as before. Nothing is fetched ahead beside the page.
    var root = document.documentElement;
    var wide = window.matchMedia ? window.matchMedia("(min-width: 80rem)") : null;
    var beside = function () { return root.classList.contains("rip-side"); };
    var keep = function (state) { try { localStorage.setItem("ripraptor.rip", state); } catch (e) { /* this page only */ } };
    // Beside the page the questions are shown over the box (site.css orders them so); they are moved over it in the
    // page itself as well, so Tab and a screen reader reach them in the order they are seen (a test of the site, 15 Dec
    // 2026: "tab order input before chips though chips shown above"). In the popup they go back under the box.
    var moreBox = sheet.querySelector("[data-ask-more]");
    var placeQuestions = function () {
      if (!moreBox || !allView) return;
      var parts = [sheet.querySelector("[data-ask-side]"), sheet.querySelector(".ask-sheet__chips:not(.ask-side__chips)")];
      var home = beside() ? allView : moreBox;
      for (var i = parts.length - 1; i >= 0; i -= 1) {
        if (parts[i]) home.insertBefore(parts[i], home.firstChild);
      }
    };
    var openBeside = function (remember) {
      root.classList.add("rip-side");
      placeQuestions();
      panel.setAttribute("role", "complementary");
      show(productView || allView);
      mood("idle");
      startExamples();
      sheet.hidden = false;
      grow(box);
      opener.setAttribute("aria-expanded", "true");
      if (remember) keep("open");
    };
    var closeBeside = function () {
      stopExamples();
      sheet.hidden = true;
      root.classList.remove("rip-side");
      placeQuestions();
      panel.setAttribute("role", "dialog");
      opener.setAttribute("aria-expanded", "false");
      keep("closed");
      askLabel();
      opener.focus({ preventScroll: true });
    };
    // A product page from 80rem (the owner, 9 Dec 2026: "Show Ask Rip in one place at a time"): the page's
    // conversation (ask.js) moves into the column's product view, under the product, so his questions, the one box to
    // type in and the conversation are together beside the page. Under the picture there is then only, while the
    // column is closed, the button that opens it (site.css), which says Continue Ask Rip once a question has been asked
    // or words typed. Closing the column keeps all of it, the words not yet sent too. Narrower, the conversation goes
    // back under the picture.
    var askHome = document.querySelector("[data-ask-home]");
    var askSlot = productView && productView.querySelector("[data-ask-slot]");
    var askButton = document.querySelector("[data-ask-side-button]");
    var askTyped = productView && productView.querySelector("[data-ask-sheet-question] input[name=question]");
    var conversation = function () { return document.querySelector("[data-ask]"); };   // ask.js swaps it for each answer
    var placeAsk = function () {
      var chat = conversation();
      if (!askHome || !askSlot || !chat) return;
      if (wide && wide.matches) {
        if (chat.parentNode !== askSlot) askSlot.appendChild(chat);
      } else if (chat.parentNode === askSlot) {
        askHome.after(chat);
      }
    };
    var askLabel = function () {
      if (!askButton) return;
      var chat = conversation();
      var started = (chat && chat.querySelector("[data-ask-you]")) || (askTyped && askTyped.value.trim());
      askButton.querySelector(".ask-open__label").textContent = started ? askButton.dataset.continue : askButton.dataset.start;
    };
    if (beside()) {
      placeQuestions();
      opener.setAttribute("aria-expanded", "true");
      startExamples();
    }
    placeAsk();
    // An answer the page opened with (a shared answer, or one asked without script) is shown in the column.
    var opened = conversation();
    if (askSlot && wide && wide.matches && !beside() && opened && opened.querySelector("[data-ask-you]")) openBeside(false);
    askLabel();
    if (wide && wide.addEventListener) {
      wide.addEventListener("change", function (event) {
        placeAsk();
        var closed = false;
        try { closed = localStorage.getItem("ripraptor.rip") === "closed"; } catch (e) { /* open */ }
        if (event.matches && !closed && sheet.hidden) openBeside(false);
        else if (!event.matches && beside()) {
          stopExamples();
          sheet.hidden = true;
          root.classList.remove("rip-side");
          placeQuestions();
          panel.setAttribute("role", "dialog");
          opener.setAttribute("aria-expanded", "false");
        }
      });
    }
    var open = function () {
      startEarly();
      var top = head ? Math.max(0, Math.round(head.getBoundingClientRect().bottom)) : 0;
      sheet.style.setProperty("--ask-sheet-top", top + "px");
      show(productView || allView);
      mood("idle");
      startExamples();
      sheet.hidden = false;
      grow(box);
      document.documentElement.classList.add("has-ask-sheet");
      opener.setAttribute("aria-expanded", "true");
      panel.focus({ preventScroll: true });
    };
    var close = function () {
      if (sheet.hidden) return;
      stopExamples();
      sheet.hidden = true;
      panel.style.transform = "";
      document.documentElement.classList.remove("has-ask-sheet");
      opener.setAttribute("aria-expanded", "false");
      opener.focus({ preventScroll: true });
    };
    opener.addEventListener("click", function (event) {
      event.preventDefault();
      if (wide && wide.matches) {
        if (beside()) closeBeside();
        else openBeside(true);
        return;
      }
      if (sheet.hidden) open();
      else close();
    });
    // Another button on the page that opens Ask Rip (a guide's Ask Rip box): it only ever opens him, and beside the
    // page, where he may be open already, it puts the cursor in his box.
    Array.prototype.forEach.call(document.querySelectorAll("[data-ask-also]"), function (also) {
      also.addEventListener("click", function (event) {
        event.preventDefault();
        if (wide && wide.matches) {
          if (!beside()) openBeside(true);
          // On a product page the box to type in is the one about this product.
          var typing = productView && !productView.hidden && productView.querySelector("[data-ask-sheet-question] input[name=question]");
          (typing || box).focus();
        } else if (sheet.hidden) open();
      });
    });
    Array.prototype.forEach.call(sheet.querySelectorAll("[data-ask-close]"), function (closer) {
      closer.addEventListener("click", function () {
        if (beside()) closeBeside();
        else close();
      });
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !beside()) close();
    });
    window.addEventListener("pageshow", function () { if (!beside()) close(); });

    // Feedback the moment anything here is tapped, until the page comes: the heading says what it is opening
    // (Searching for the words of a suggested search), the tapped thing turns a spinner and a screen reader hears it.
    var goingLine = sheet.querySelector("[data-ask-going]");
    var going = function (link) {
      var named = link.querySelector(".ask-sheet__way-name, .ask-pick__name");
      var what = ((named || link).textContent || link.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim()
        || link.getAttribute("aria-label") || "";
      var line = link.hasAttribute("data-ask-search")
        ? title.getAttribute("data-title-search").replace("{words}", what)
        : title.getAttribute("data-title-opening").replace("{what}", what);
      panel.classList.add("is-going");
      mood("thinking");
      link.classList.add("is-opening");
      link.setAttribute("aria-busy", "true");
      if (link.hasAttribute("data-ask-search")) sheetForm.classList.add("is-searching");
      title.textContent = line;
      goingLine.textContent = line;
    };
    sheet.addEventListener("click", function (event) {
      var link = event.target.closest && event.target.closest("a[href]");
      if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey
          || event.altKey || link.target === "_blank") return;
      going(link);
    });
    window.addEventListener("pageshow", function () {
      panel.classList.remove("is-going");
      Array.prototype.forEach.call(sheet.querySelectorAll(".is-opening"), function (link) {
        link.classList.remove("is-opening");
        link.removeAttribute("aria-busy");
      });
      goingLine.textContent = "";
    });

    // The arrow that sends shows once there are words.
    Array.prototype.forEach.call(sheet.querySelectorAll("[data-has-words]"), function (field) {
      var mark = function () { field.form.classList.toggle("has-words", !!field.value.trim()); };
      field.addEventListener("input", mark);
      window.addEventListener("pageshow", mark);
    });
    box.addEventListener("input", function () {
      if (!sheetForm.classList.contains("is-searching")) mood(box.value.trim() ? "listening" : "idle");
    });
    // Enter sends, as in a search box; Shift and Enter starts a new line.
    box.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || event.shiftKey) return;
      event.preventDefault();
      if (!box.value.trim()) return;
      if (sheetForm.requestSubmit) sheetForm.requestSubmit();
      else sheetForm.submit();
    });
    // Rip takes a second or two: the box says so, with the spinner in place of the glass, and cannot be sent twice.
    var send = sheetForm.querySelector("[data-working]");
    var sendWords = send.getAttribute("aria-label");
    var status = sheetForm.querySelector("[data-voice-status]");
    sheetForm.addEventListener("submit", function () {
      mood("thinking");
      sheetForm.classList.add("is-searching");
      box.readOnly = true;
      send.setAttribute("aria-label", send.getAttribute("data-working"));
      send.disabled = true;
      if (status) { status.textContent = send.getAttribute("data-working"); status.hidden = false; }
    });
    window.addEventListener("pageshow", function () {
      sheetForm.classList.remove("is-searching");
      box.readOnly = false;
      send.setAttribute("aria-label", sendWords);
      send.disabled = false;
    });
    // Rip's reply to small talk, shown here in the popup (the owner, 15 Nov 2026, from the suggestions): ask-reply.js
    // asks for it in place and hands it over (ripreply). The box is ready again under his words, the microphone too,
    // and today's deal steps aside so the popup still fits a phone.
    var reply = sheet.querySelector("[data-ask-reply]");
    // What was asked in this tab and what Rip did (ask-reply.js notes each, ripraptor.chat in sessionStorage): kept
    // while you browse, so closing and opening Ask Rip, or the page Rip opened, loses nothing. Shown beside the page.
    var log = sheet.querySelector("[data-ask-log]");
    var said = function () {
      try { return JSON.parse(sessionStorage.getItem("ripraptor.chat") || "[]"); } catch (e) { return []; }
    };
    var drawLog = function () {
      if (!log) return;
      var entries = said();
      log.textContent = "";
      entries.forEach(function (entry) {
        var item = document.createElement("li");
        var asked = document.createElement("span");
        asked.className = "ask-sheet__log-q";
        asked.textContent = log.getAttribute("data-you") + ": " + entry.q;
        item.appendChild(asked);
        var answered = document.createElement(entry.go ? "a" : "span");
        answered.className = "ask-sheet__log-a";
        if (entry.go) {
          answered.href = entry.go;
          answered.textContent = log.getAttribute("data-went");
        } else {
          answered.textContent = entry.a || "";
        }
        item.appendChild(document.createElement("br"));
        item.appendChild(answered);
        log.appendChild(item);
      });
      log.hidden = !entries.length;
    };
    drawLog();
    window.ripNote = function (entry) {
      var entries = said().concat([entry]).slice(-6);
      try { sessionStorage.setItem("ripraptor.chat", JSON.stringify(entries)); } catch (e) { /* this page only */ }
      drawLog();
    };
    sheetForm.addEventListener("ripreply", function (event) {
      if (event.detail.q) window.ripNote({ q: event.detail.q, a: event.detail.chat });
      sheetForm.classList.remove("is-searching");
      box.readOnly = false;
      send.setAttribute("aria-label", sendWords);
      send.disabled = false;
      sheetForm.dispatchEvent(new CustomEvent("ripdone"));
      resting();
      if (status) { status.textContent = ""; status.hidden = true; }
      reply.textContent = event.detail.chat;
      reply.hidden = false;
      panel.classList.add("has-reply");
      box.value = "";
      box.dispatchEvent(new Event("input", { bubbles: true }));
      mood("happy");
      box.focus();
    });

    // The microphone turns the popup into its listening view: Listening, what to say, the words as they come, a big
    // stop button and what is sent; then Searching for what was heard until the results come.
    var mic = sheetForm.querySelector("[data-voice]");
    var stopper = sheet.querySelector("[data-ask-stop]");
    var resting = function () {
      mood(box.value.trim() ? "listening" : "idle");
      panel.classList.remove("is-listening", "is-voice-searching");
      stopper.disabled = false;
      listen.hidden = true;
      sub.hidden = true;
      title.textContent = title.getAttribute("data-title-all");
    };
    sheetForm.addEventListener("ripvoice", function (event) {
      var state = event.detail.state;
      if (state === "listening") {
        mood("listening");
        panel.classList.add("is-listening");
        listen.hidden = false;
        sub.hidden = false;
        title.textContent = title.getAttribute("data-title-listening");
      } else if (state === "searching") {
        // The words stay in the box; the stop button becomes the spinner in its place, so nothing jumps.
        panel.classList.remove("is-listening");
        panel.classList.add("is-voice-searching");
        mood("thinking");
        stopper.disabled = true;
        listen.hidden = false;   // the microphone rests a moment before it searches, which put the view away
        sub.hidden = true;
        title.textContent = title.getAttribute("data-title-searching");
      } else if (!panel.classList.contains("is-voice-searching")) {
        resting();
      }
    });
    stopper.addEventListener("click", function () {
      if (mic) mic.click();   // a listening microphone stops when tapped again
    });
    window.addEventListener("pageshow", resting);

    // On a product page: Ask about something else shows the search; a question goes to the Ask Rip box in the price
    // box (ask.js), which answers there, so the popup closes first. A typed one is put in that box and sent from it.
    var other = sheet.querySelector("[data-ask-other]");
    if (other) {
      other.addEventListener("click", function () {
        show(allView);
        box.focus();
      });
    }
    // Beside the page the conversation is in the column itself (placeAsk), so it stays open and answers there.
    var questions = sheet.querySelector("form[data-ask-strip]");
    if (questions) questions.addEventListener("submit", function () { if (!beside()) close(); });
    var typed = sheet.querySelector("[data-ask-sheet-question]");
    if (typed) {
      typed.addEventListener("submit", function (event) {
        var target = document.getElementById("ask-question");
        if (!target || !target.form) return;   // no box on the page: the form posts the plain way
        event.preventDefault();
        var words = typed.querySelector("[name=question]");
        target.value = words.value;
        if (beside()) words.value = "";   // it shows as the question in the conversation above
        else close();
        if (target.form.requestSubmit) target.form.requestSubmit();
        else target.form.submit();
      });
    }

    // On a phone the popup is a sheet from the foot of the screen: a swipe down on its top closes it. Only its
    // position changes while the finger moves.
    var drag = null;
    var DRAG_CLOSE = 80;
    var sheetLayout = window.matchMedia("(max-width: 47.99rem)");
    Array.prototype.forEach.call(sheet.querySelectorAll("[data-ask-grip]"), function (grip) {
      grip.addEventListener("pointerdown", function (event) {
        if (!sheetLayout.matches || event.button !== 0 || event.target.closest("button, a, input, textarea")) return;
        drag = { y: event.clientY, moved: 0, id: event.pointerId };
        panel.classList.add("is-dragging");
        grip.setPointerCapture(event.pointerId);
      });
      grip.addEventListener("pointermove", function (event) {
        if (!drag || event.pointerId !== drag.id) return;
        drag.moved = Math.max(0, event.clientY - drag.y);
        panel.style.transform = "translateY(" + drag.moved + "px)";
      });
      var end = function (event) {
        if (!drag || event.pointerId !== drag.id) return;
        var moved = drag.moved;
        drag = null;
        panel.classList.remove("is-dragging");
        panel.style.transform = "";
        if (moved > DRAG_CLOSE) close();
      };
      grip.addEventListener("pointerup", end);
      grip.addEventListener("pointercancel", end);
    });
  }

  // A photo, on the list builder and on Search by photo: the file field becomes a button, a small copy of the chosen
  // photo shows with Remove photo, and the photo is made smaller here (its longest side 1568 pixels, as the server
  // would) so it uploads in a moment on a phone's data. If the browser cannot shrink it, the photo goes as it is. On
  // Search by photo (data-photo-send) the photo is the whole question, so it is sent as soon as it is ready.
  var EDGE = 1568;
  var drawn = function (bitmap, edge) {
    var scale = Math.min(1, edge / Math.max(bitmap.width, bitmap.height));
    var canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas;
  };
  var picker = document.querySelector("[data-photo]");
  if (picker) {
    var input = picker.querySelector("input[type=file]");
    var pick = picker.querySelector("label");
    var chosen = picker.querySelector("[data-photo-chosen]");
    var thumb = chosen.querySelector("[data-photo-thumb]");
    var THUMB = 160;
    pick.classList.add("button", "button--quiet");
    input.classList.add("visually-hidden");
    var show = function (preview) {
      chosen.hidden = false;
      pick.hidden = true;
      if (preview) { thumb.src = preview; thumb.hidden = false; }
      if (picker.hasAttribute("data-photo-send") && input.form) {
        if (input.form.requestSubmit) input.form.requestSubmit();
        else input.form.submit();
      }
    };
    var clear = function () {
      input.value = "";
      chosen.hidden = true;
      thumb.hidden = true;
      thumb.removeAttribute("src");
      pick.hidden = false;
    };
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      if (!file) { clear(); return; }
      if (!window.createImageBitmap || !window.DataTransfer) { show(""); return; }
      createImageBitmap(file).then(function (bitmap) {
        var full = drawn(bitmap, EDGE);
        var preview = drawn(bitmap, THUMB).toDataURL("image/jpeg", 0.7);
        if (bitmap.close) bitmap.close();
        full.toBlob(function (blob) {
          if (blob && input.files && input.files[0] === file) {
            var smaller = new DataTransfer();
            smaller.items.add(new File([blob], "list.jpg", { type: "image/jpeg" }));
            input.files = smaller.files;
          }
          show(preview);
        }, "image/jpeg", 0.85);
      }).catch(function () { show(""); });
    });
    chosen.querySelector("[data-photo-remove]").addEventListener("click", function () {
      clear();
      input.focus();   // the file field, hidden from sight but still where the keyboard goes
    });
  }

  // The camera in a search box (the owner, 1 Dec 2026: "When you press the photo button make it open camera or photo
  // gallery not take to another page yet once you have selected the photo then it can redirect to the page if it has
  // too"). On a phone a tap asks which (photo_sheet.html): Take a photo opens the camera, Choose from your photos the
  // phone's photos. The phone's own chooser used to ask, and newer Android phones open their photos alone (the owner,
  // 7 Dec 2026: "it won't let you take a picture. It will only let you go into your photos, which is wrong"). A camera
  // marked data-photo-search="camera" (the scanner's and a missed barcode's Take a photo of the front) opens the
  // camera at once. On a computer the file chooser opens, as it has no camera to choose. While it is open the page
  // asks Search by photo for the form's token (web.views.search_photo). The chosen photo is made smaller, as above, and sent from
  // here while the box says Rip is looking, as a voice search does; then the page goes where Rip's answer is. When
  // Rip takes no photo now (switched off, or no questions left) or anything fails, Search by photo opens and says
  // why. Without script, or a browser without what this needs, the camera is the plain link to that page.
  var cameras = document.querySelectorAll("[data-photo-search]");
  if (cameras.length && window.fetch && window.FormData && window.Promise) {
    var photo = document.createElement("input");
    photo.type = "file";
    photo.accept = "image/*";
    photo.className = "visually-hidden";
    photo.tabIndex = -1;
    photo.setAttribute("aria-hidden", "true");
    document.body.appendChild(photo);
    var tapped = null;
    var pass = null;
    var asking = function (url, options) {
      options = options || {};
      options.credentials = "same-origin";
      options.headers = Object.assign({ "X-Photo": "1" }, options.headers || {});
      return fetch(url, options).then(function (response) {
        if (!response.ok) throw new Error(String(response.status));
        return response.json();
      });
    };
    var smaller = function (file) {
      if (!window.createImageBitmap) return Promise.resolve(file);
      return createImageBitmap(file).then(function (bitmap) {
        var full = drawn(bitmap, EDGE);
        if (bitmap.close) bitmap.close();
        return new Promise(function (resolve) {
          full.toBlob(function (blob) { resolve(blob || file); }, "image/jpeg", 0.85);
        });
      }).catch(function () { return file; });
    };
    // The search box that says Rip is looking: the camera's own, or for a camera outside one (the scanner's, a
    // missed barcode's) the first on the page that shows.
    var parts = function (camera) {
      var form = camera.closest("form");
      for (var n = 0; !form && n < cameras.length; n += 1) {
        var boxed = cameras[n].closest("form");
        if (boxed && boxed.offsetParent !== null) form = boxed;
      }
      return {
        form: form,
        field: form && form.querySelector("[name=q]"),
        status: form && form.querySelector("[data-voice-status]"),
      };
    };
    var looking = function (camera) {
      var got = parts(camera);
      var line = camera.getAttribute("data-photo-working") || "";
      camera.setAttribute("aria-busy", "true");
      if (got.form) got.form.classList.add("is-searching");
      if (got.field) {
        if (!got.field.hasAttribute("data-photo-hint")) got.field.setAttribute("data-photo-hint", got.field.getAttribute("placeholder") || "");
        got.field.value = "";
        got.field.setAttribute("placeholder", line);
        got.field.readOnly = true;
        shown(got.field, line, true);
      }
      if (got.status) { got.status.textContent = line; got.status.hidden = false; }
      // The Ask popup shows its own searching view, as for a voice search.
      camera.dispatchEvent(new CustomEvent("ripvoice", { bubbles: true, detail: { state: "searching", line: line } }));
    };
    // Coming back to the page (the back button keeps it as it was): ready again.
    window.addEventListener("pageshow", function () {
      Array.prototype.forEach.call(cameras, function (camera) {
        if (camera.getAttribute("aria-busy") !== "true") return;
        var got = parts(camera);
        camera.removeAttribute("aria-busy");
        if (got.form) got.form.classList.remove("is-searching");
        if (got.field) {
          got.field.setAttribute("placeholder", got.field.getAttribute("data-photo-hint") || "");
          got.field.readOnly = false;
          shown(got.field, "");
        }
        if (got.status) { got.status.textContent = ""; got.status.hidden = true; }
      });
    });
    // Take a photo (the camera) or choose one: the file field with or without capture.
    var choose = function (take) {
      if (take) photo.setAttribute("capture", "environment");
      else photo.removeAttribute("capture");
      photo.value = "";
      photo.click();
    };
    var choice = document.querySelector("[data-photo-sheet]");
    var handheld = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
    if (choice && choice.showModal) {
      choice.querySelector("[data-photo-take]").addEventListener("click", function () { choice.close(); choose(true); });
      choice.querySelector("[data-photo-pick]").addEventListener("click", function () { choice.close(); choose(false); });
      choice.querySelector("[data-photo-close]").addEventListener("click", function () { choice.close(); });
      choice.addEventListener("click", function (event) { if (event.target === choice) choice.close(); });
    }
    Array.prototype.forEach.call(cameras, function (camera) {
      camera.addEventListener("click", function (event) {
        event.preventDefault();
        if (camera.getAttribute("aria-busy") === "true") return;   // one photo at a time
        tapped = camera;
        pass = asking(camera.href).catch(function () { return { token: "" }; });
        if (camera.getAttribute("data-photo-search") === "camera") choose(true);
        else if (handheld && choice && choice.showModal) choice.showModal();
        else choose(false);
      });
    });
    photo.addEventListener("change", function () {
      var file = photo.files && photo.files[0];
      var camera = tapped;
      if (!file || !camera) return;
      var page = camera.href;
      looking(camera);
      Promise.all([pass, smaller(file)]).then(function (got) {
        if (!got[0].token) { window.location.href = page; return null; }
        var body = new FormData();
        body.append("photo", got[1], "photo.jpg");
        return asking(page, { method: "POST", body: body, headers: { "X-CSRFToken": got[0].token } }).then(function (reply) {
          window.location.href = reply.go || page;
        });
      }).catch(function () { window.location.href = page; });
    });
  }

  // Feedback: reading a photo takes a few seconds, so the button says so and cannot be pressed twice. Coming back to
  // the page puts it back as it was.
  var form = document.querySelector("[data-rip-list]");
  if (form) {
    var send = form.querySelector("[data-working]");
    var words = send ? send.textContent : "";
    form.addEventListener("submit", function () {
      if (!send) return;
      send.textContent = send.getAttribute("data-working");
      send.setAttribute("aria-disabled", "true");
      send.disabled = true;
    });
    window.addEventListener("pageshow", function () {
      if (!send) return;
      send.textContent = words;
      send.removeAttribute("aria-disabled");
      send.disabled = false;
    });
  }
})();
