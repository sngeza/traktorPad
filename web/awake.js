// Keeps the iPad screen from dimming and locking while a deck is playing,
// and for GRACE_MS after the last one stops; otherwise the iPad sleeps as
// usual. app.js calls window.TraktorPadAwake(anyDeckPlaying).
//
// The Screen Wake Lock API only exists in secure contexts (https or
// localhost), and the iPad reaches this page over plain http on the LAN, so
// there it falls back to the old trick: play a tiny silent video. Safari
// holds the display awake while a video with an audio track plays, but not
// one with the loop attribute, so it is rewound by hand instead. Playback
// needs a user gesture: the Keep awake button (green while the screen is held
// awake, red when not) is that tap. After that playback is
// restarted whenever it stops (end of clip, app switch, screen off).
(function () {
  "use strict";

  var GRACE_MS = 5 * 60 * 1000;   // a pause between tracks is not a reason to sleep
  var CHECK_MS = 3000;

  var VIDEO = "data:video/mp4;base64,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";

  var playing = false;
  var lastPlaying = Date.now();     // opening the page counts as activity

  function wanted() {
    return playing || Date.now() - lastPlaying < GRACE_MS;
  }

  var hold, release, isOn;
  var button = document.getElementById("awake");

  function show() {
    if (button) button.dataset.on = String(isOn());
  }

  if ("wakeLock" in navigator) {
    var lock = null;
    var pending = false;
    hold = function () {
      if (lock || pending || document.visibilityState !== "visible") return;
      pending = true;
      navigator.wakeLock.request("screen").then(function (sentinel) {
        pending = false;
        lock = sentinel;
        lock.addEventListener("release", function () { lock = null; show(); });
        if (!wanted()) release();
        show();
      }, function () { pending = false; });
    };
    release = function () {
      if (lock) { lock.release().catch(function () {}); lock = null; }
      show();
    };
    isOn = function () { return !!lock; };
  } else {
    var video = document.createElement("video");
    video.setAttribute("playsinline", "");
    video.setAttribute("webkit-playsinline", "");
    video.setAttribute("title", "TraktorPad keep awake");
    video.src = VIDEO;
    // Rewind well before the 2 s clip ends; if a late timeupdate lets it end
    // anyway, the "ended" handler and the periodic check restart it.
    video.addEventListener("timeupdate", function () {
      if (video.currentTime > 1) video.currentTime = Math.random() * 0.5;
    });
    hold = function () {
      if (!video.paused && !video.ended) return;
      if (video.ended) video.currentTime = 0;
      var played = video.play();
      if (played && played.catch) played.catch(function () {});
    };
    release = function () {
      if (!video.paused) video.pause();
    };
    isOn = function () { return !video.paused && !video.ended; };
    video.addEventListener("playing", show);
    video.addEventListener("ended", function () { show(); if (wanted()) hold(); });
    video.addEventListener("pause", function () {
      show();
      if (wanted()) setTimeout(function () { if (wanted()) hold(); }, 500);
    });
  }

  function update() {
    if (wanted()) hold();
    else release();
    show();
  }

  window.TraktorPadAwake = function (anyPlaying) {
    if (anyPlaying || playing) lastPlaying = Date.now();
    playing = !!anyPlaying;
    update();
  };

  // Playback needs a user gesture. The Keep awake button is that tap: it
  // starts (or restarts) playback and counts as activity, so the screen
  // stays on for GRACE_MS even with nothing playing. A video once started by
  // a gesture may be restarted from script later, when a deck starts.
  if (button) {
    button.addEventListener("click", function () {
      lastPlaying = Date.now();
      hold();
      show();
    });
  }
  // Any other tap (re)starts it too, but only while it is wanted. Capture
  // phase, so the touch handlers in app.js never swallow it.
  document.addEventListener("touchend", update, true);
  document.addEventListener("click", update, true);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") update();
  });
  setInterval(update, CHECK_MS);
  update();
})();
