import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import Pharmacist from './Pharmacist.jsx'
import './styles.css'

function Root() {
  const [hash, setHash] = React.useState(window.location.hash)
  React.useEffect(() => {
    const on = () => setHash(window.location.hash)
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return hash === '#pharmacist' ? <Pharmacist /> : <App />
}

createRoot(document.getElementById('root')).render(<Root />)
