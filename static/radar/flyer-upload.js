// Snap a flyer: pick or drop a photo, preview it, and send it to be read without leaving the page.
// On Create Event the form sits in a pop-up; /my-events/new/flyer/ keeps it as a page for when this script can't run.
(() => {
  const form = document.querySelector('[data-flyer-form]');
  if (!form) return;
  const input = form.querySelector('input[type="file"]');
  const drop = form.querySelector('[data-flyer-drop]');
  const thumb = form.querySelector('[data-flyer-thumb]');
  const text = form.querySelector('[data-flyer-text]');
  const status = form.querySelector('[data-flyer-status]');
  const errorBox = form.querySelector('[data-flyer-error]');
  const left = form.querySelector('[data-flyer-left]');
  const submit = form.querySelector('[data-flyer-submit]');
  const dialog = form.closest('dialog');
  const accepted = input.accept.split(',');
  const maxBytes = Number(form.dataset.maxBytes) || 10 * 1024 * 1024;
  let busy = false;

  const showError = (message) => {
    errorBox.textContent = message;
    errorBox.hidden = !message;
  };

  const problemWith = (file) => {
    if (!accepted.includes(file.type)) return 'Upload a JPG, PNG or WebP photo of the flyer.';
    if (file.size > maxBytes) return `Choose an image under ${Math.floor(maxBytes / (1024 * 1024))} MB.`;
    return '';
  };

  const preview = (file) => {
    if (thumb.src) URL.revokeObjectURL(thumb.src);
    thumb.src = URL.createObjectURL(file);
    thumb.hidden = false;
    text.hidden = true;
    status.textContent = `${file.name} is ready. Select "Read flyer".`;
  };

  // A dropped file goes into the file input, so the form posts it like a picked one.
  const useFile = (file) => {
    const problem = problemWith(file);
    showError(problem);
    if (problem) return;
    try {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      input.files = transfer.files;
    } catch {
      showError("This browser can't take dropped files. Select the box to choose the image instead.");
      return;
    }
    preview(file);
  };

  input.addEventListener('change', () => {
    const file = input.files[0];
    if (!file) return;
    const problem = problemWith(file);
    showError(problem);
    if (problem) {
      input.value = '';
      return;
    }
    preview(file);
  });

  // Drag and drop. Dropping anywhere on the form (or the pop-up) counts, so a near miss doesn't open the image in the tab.
  const dropTarget = dialog || form;
  let depth = 0;
  const hasFiles = (event) => [...(event.dataTransfer?.types || [])].includes('Files');
  dropTarget.addEventListener('dragenter', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth += 1;
    drop.classList.add('is-dragging');
  });
  dropTarget.addEventListener('dragover', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = busy ? 'none' : 'copy';
  });
  dropTarget.addEventListener('dragleave', () => {
    depth = Math.max(0, depth - 1);
    if (!depth) drop.classList.remove('is-dragging');
  });
  dropTarget.addEventListener('drop', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth = 0;
    drop.classList.remove('is-dragging');
    const file = event.dataTransfer.files[0];
    if (file && !busy) useFile(file);
  });

  const setBusy = (value) => {
    busy = value;
    submit.disabled = value || left?.textContent.trim() === '0';
    submit.textContent = value ? 'Reading…' : 'Read flyer';
    form.setAttribute('aria-busy', String(value));
  };

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (busy) return;
    if (!input.files.length) {
      showError('Choose a photo of your flyer first.');
      return;
    }
    showError('');
    setBusy(true);
    status.textContent = 'Reading your flyer. This usually takes a few seconds.';
    let data = null;
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        body: new FormData(form),
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
      });
      data = await response.json();
    } catch {
      data = { error: "Couldn't reach Radar. Check your connection and try again." };
    }
    if (data?.redirect) {
      status.textContent = 'Done. Opening the filled-in form…';
      window.location.assign(data.redirect);
      return;
    }
    if (left && typeof data?.uploads_left === 'number') left.textContent = data.uploads_left;
    setBusy(false);
    status.textContent = '';
    showError(data?.error || 'Something went wrong. Try again.');
  });

  if (!dialog) return;

  // The pop-up on Create Event. The "Snap a flyer" link still goes to the upload page if this never runs.
  const open = () => {
    if (!dialog.open) dialog.showModal();
  };
  document.querySelectorAll('[data-flyer-open]').forEach((trigger) => {
    trigger.addEventListener('click', (event) => {
      if (!dialog.showModal) return; // Very old browser: follow the link to the page.
      event.preventDefault();
      open();
    });
  });
  dialog.querySelectorAll('[data-flyer-close]').forEach((button) => {
    button.addEventListener('click', () => {
      if (!busy) dialog.close();
    });
  });
  dialog.addEventListener('cancel', (event) => {
    if (busy) event.preventDefault(); // Keep it open while the flyer is being read.
  });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog && !busy) dialog.close(); // A click on the backdrop.
  });

  // Dropping an image straight onto the "Have a flyer already?" card opens the pop-up with it.
  const card = document.querySelector('.snap-card');
  if (card && dialog.showModal) {
    card.addEventListener('dragover', (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      card.classList.add('is-dragging');
    });
    card.addEventListener('dragleave', (event) => {
      if (!card.contains(event.relatedTarget)) card.classList.remove('is-dragging');
    });
    card.addEventListener('drop', (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      card.classList.remove('is-dragging');
      open();
      const file = event.dataTransfer.files[0];
      if (file) useFile(file);
    });
  }
})();
