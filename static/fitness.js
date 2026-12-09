document.querySelectorAll("form[data-pending]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (form.dataset.busy) {
      event.preventDefault();
      return;
    }
    form.dataset.busy = "true";
    const status = form.querySelector("[data-status]");
    if (status) status.textContent = "Working…";
  });
  window.addEventListener("pageshow", () => {
    delete form.dataset.busy;
    const status = form.querySelector("[data-status]");
    if (status) status.textContent = "";
  });
});

const scanner = document.querySelector("#barcode-start");
if (scanner && "BarcodeDetector" in window && navigator.mediaDevices?.getUserMedia) {
  const video = document.querySelector("#barcode-video");
  const field = document.querySelector("#food-query");
  const status = document.querySelector("#barcode-status");
  let stream;
  let timer;
  let active = false;
  let generation = 0;
  function stop(message) {
    active = false;
    generation += 1;
    clearTimeout(timer);
    stream?.getTracks().forEach((track) => track.stop());
    stream = undefined;
    video.srcObject = null;
    video.hidden = true;
    scanner.textContent = "Scan barcode";
    status.hidden = !message;
    status.textContent = message || "";
  }
  window.addEventListener("pagehide", () => stop());
  BarcodeDetector.getSupportedFormats().then((supported) => {
    const formats = ["ean_13", "ean_8", "upc_a", "upc_e"].filter((format) => supported.includes(format));
    if (!formats.length) return;
    const detector = new BarcodeDetector({formats});
    scanner.hidden = false;
    scanner.addEventListener("click", async () => {
      if (active) {
        stop();
        return;
      }
      active = true;
      const current = ++generation;
      scanner.textContent = "Stop scanning";
      status.hidden = false;
      status.textContent = "Opening camera…";
      try {
        const requested = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment"}});
        if (generation !== current) {
          requested.getTracks().forEach((track) => track.stop());
          return;
        }
        stream = requested;
        video.srcObject = stream;
        video.hidden = false;
        await video.play();
        if (generation !== current) return;
        status.textContent = "Hold a barcode in front of the camera.";
        const started = Date.now();
        async function scan() {
          if (generation !== current) return;
          try {
            const result = await detector.detect(video);
            if (generation !== current) return;
            const barcode = result.find((item) => /^[0-9]{8,14}$/.test(item.rawValue));
            if (barcode) {
              field.value = barcode.rawValue;
              stop("Barcode found. Select Search to look it up.");
              field.focus();
            } else if (Date.now() - started > 30000) {
              stop("No barcode found. Try again or enter it manually.");
            } else {
              timer = setTimeout(scan, 250);
            }
          } catch {
            if (generation === current) stop("Scanning failed. You can enter the barcode manually.");
          }
        }
        scan();
      } catch {
        if (generation === current) stop("Camera unavailable. You can enter the barcode manually.");
      }
    });
  }).catch(() => {});
}
