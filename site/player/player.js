// Videos von Bluesky: Vor dem Klick gibt es keinen Kontakt zu Bluesky.
// Der Klick lädt den Player (hls.js, liegt auf diesem Server) und dann das Video.
(function () {
  var ZEITLIMIT = 10000;
  var skript = document.currentScript;
  var hlsLaden = null;

  function hls() {
    if (!hlsLaden) {
      hlsLaden = new Promise(function (ok, fehler) {
        var s = document.createElement("script");
        s.src = skript.getAttribute("data-hls");
        s.onload = ok;
        s.onerror = function () { s.remove(); hlsLaden = null; fehler(); };
        document.head.appendChild(s);
      });
    }
    return hlsLaden;
  }

  function einrichten(box) {
    var rahmen = box.querySelector(".video-rahmen");
    var knopf = box.querySelector(".video-play");
    var status = box.querySelector(".video-status");
    var video = null, player = null, uhr = null, lauf = 0;

    function aufraeumen() {
      clearTimeout(uhr);
      if (player) { player.destroy(); player = null; }
      if (video) { video.removeAttribute("src"); video.load(); video.remove(); video = null; }
      box.classList.remove("laedt", "laeuft");
      knopf.disabled = false;
    }

    function fehler() {
      var fokus = box.contains(document.activeElement) || document.activeElement === document.body;
      lauf++;
      aufraeumen();
      box.classList.add("fehler");
      status.innerHTML = "<strong>Das Video lädt gerade nicht.</strong> " +
        "Bluesky antwortet nicht oder das Video wurde gelöscht.";
      knopf.textContent = "Nochmal versuchen";
      knopf.setAttribute("aria-label", "Nochmal versuchen: " + box.getAttribute("data-titel"));
      if (fokus) knopf.focus();
    }

    function start() {
      var nr = ++lauf;
      aufraeumen();
      box.classList.remove("fehler");
      box.classList.add("laedt");
      knopf.disabled = true;
      status.textContent = "Video lädt …";
      uhr = setTimeout(fehler, ZEITLIMIT);

      video = document.createElement("video");
      video.controls = true;
      video.playsInline = true;
      video.setAttribute("aria-label", box.getAttribute("data-titel"));
      video.addEventListener("loadeddata", function () {
        clearTimeout(uhr);
        box.classList.remove("laedt");
        box.classList.add("laeuft");
        status.textContent = "";
        this.focus();
      });
      video.addEventListener("play", function () {   // immer nur ein Video
        var dieses = this;
        document.querySelectorAll(".video video").forEach(function (v) { if (v !== dieses) v.pause(); });
      });
      rahmen.appendChild(video);
      var adresse = box.getAttribute("data-video");

      function abspielen() {
        var p = video.play();
        if (p) p.catch(function () {});   // Autoplay gesperrt: Bedienelemente sind da
      }

      // iPhone: kann HLS selbst und kennt kein MediaSource
      if (!window.MediaSource && video.canPlayType("application/vnd.apple.mpegurl")) {
        video.addEventListener("error", function () { if (nr === lauf) fehler(); });
        video.src = adresse;
        abspielen();
        return;
      }
      hls().then(function () {
        if (nr !== lauf) return;
        if (!window.Hls.isSupported()) return fehler();
        var gerettet = false;
        player = new window.Hls({ capLevelToPlayerSize: true });
        player.on(window.Hls.Events.ERROR, function (_, d) {
          if (nr !== lauf || !d.fatal) return;
          if (d.type === window.Hls.ErrorTypes.MEDIA_ERROR && !gerettet) {
            gerettet = true;
            player.recoverMediaError();
          } else {
            fehler();
          }
        });
        player.loadSource(adresse);
        player.attachMedia(video);
        abspielen();
      }).catch(function () { if (nr === lauf) fehler(); });
    }

    knopf.addEventListener("click", start);
    box.querySelector(".video-start").hidden = false;
  }

  document.querySelectorAll(".video[data-video]").forEach(einrichten);
})();
