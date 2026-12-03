import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import LiveReview from './LiveReview.tsx'

const demo = new URLSearchParams(window.location.search).get('demo') === '1'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {demo ? <App /> : <LiveReview />}
  </StrictMode>,
)