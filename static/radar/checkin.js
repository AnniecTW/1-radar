// Check-in mode: scan ticket QR codes with the camera (FR-30, FR-31). Manual check-in is plain forms.
(() => {
  const scanner = document.getElementById('scanner');
  if (!scanner) return;
  const video = document.getElementById('scan-video');
  const canvas = document.getElementById('scan-canvas');
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const result = document.getElementById('scan-result');
  const hint = document.getElementById('scan-hint');
  const startButton = document.getElementById('scan-start');
  const csrf = scanner.querySelector('input[name=csrfmiddlewaretoken]').value;
  let busy = false;
  let lastCode = '';
  let lastAt = 0;

  const show = (ok, message) => {
    result.className = `scan-result ${ok ? 'ok' : 'fail'}`;
    result.textContent = message;
    result.hidden = false;
    setTimeout(() => { result.hidden = true; busy = false; }, 2500);
  };

  const submit = async (code) => {
    busy = true;
    try {
      const response = await fetch(scanner.dataset.scanUrl, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrf, 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({ code }),
      });
      if (!response.ok) throw new Error(String(response.status));
      const data = await response.json();
      document.getElementById('checkin-count').textContent = data.checked_in;
      document.getElementById('going-count').textContent = data.going;
      show(data.ok, data.message);
    } catch {
      show(false, "Couldn't reach Radar. Try again or use manual check-in.");
    }
  };

  const tick = () => {
    if (video.readyState === video.HAVE_ENOUGH_DATA && !busy) {
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      ctx.drawImage(video, 0, 0);
      const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const found = window.jsQR && jsQR(image.data, image.width, image.height);
      if (found && found.data && (found.data !== lastCode || Date.now() - lastAt > 4000)) {
        lastCode = found.data;
        lastAt = Date.now();
        submit(found.data);
      }
    }
    requestAnimationFrame(tick);
  };

  startButton.addEventListener('click', async () => {
    try {
      video.srcObject = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
      await video.play();
      startButton.hidden = true;
      requestAnimationFrame(tick);
    } catch {
      hint.textContent = 'Camera unavailable. Allow camera access, or use manual check-in below.';
    }
  });
})();
