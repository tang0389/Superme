import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'

// Opened by macOS at login ("Reopen windows"), the window loads this page while it is hidden and WebKit can then paint
// nothing at all (user 2026-11-06). In the window, a page that loaded hidden reloads once when it is first shown.
if (document.visibilityState === 'hidden') {
  const shown = () => {
    if (document.visibilityState !== 'visible') return
    document.removeEventListener('visibilitychange', shown)
    if (window.supermeWindow) window.location.reload()
  }
  document.addEventListener('visibilitychange', shown)
}

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>)
