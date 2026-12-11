// Preferences: the "You have unsaved changes" bar (templates/accounts/_save_bar.html). The banner's own Save button
// shows only without JavaScript.
(() => {
  const bar = document.getElementById('save-bar')
  const form = bar && document.getElementById(bar.dataset.form)
  if (!form) return
  const status = document.getElementById('save-bar-status')
  const returnedWithErrors = 'unsaved' in bar.dataset
  let leaving = false // Saving or discarding, so don't ask before the page goes away.

  // Compare with what the server sent, so undoing a change by hand hides the bar again.
  const isChanged = (control) => {
    if (control.type === 'checkbox' || control.type === 'radio') return control.checked !== control.defaultChecked
    if (control.tagName === 'SELECT') {
      const saved = [...control.options].find((option) => option.defaultSelected) || control.options[0]
      return Boolean(saved) && control.value !== saved.value
    }
    return false
  }
  const hasChanges = () => returnedWithErrors || [...form.elements].some(isChanged)

  const refresh = () => {
    const show = hasChanges()
    if (show === !bar.hidden) return
    bar.hidden = !show
    status.textContent = show ? 'You have unsaved changes' : ''
  }

  document.querySelectorAll('[data-save-fallback]').forEach((element) => { element.hidden = true })
  document.addEventListener('change', (event) => { if (event.target.form === form) refresh() })
  form.addEventListener('submit', () => { leaving = true })

  bar.querySelector('[data-discard]').addEventListener('click', () => {
    if (returnedWithErrors) {
      leaving = true
      window.location.assign(window.location.pathname)
      return
    }
    form.reset()
    document.getElementById('interest-chips')?.dispatchEvent(new Event('change')) // Updates "N selected".
    refresh()
    document.querySelector('.banner h1')?.focus({ preventScroll: true }) // The button just disappeared.
  })

  window.addEventListener('beforeunload', (event) => {
    if (!leaving && hasChanges()) event.preventDefault()
  })
  // Also covers Back and Forward, where the browser may restore choices that weren't saved.
  window.addEventListener('pageshow', () => { leaving = false; refresh() })
})()
