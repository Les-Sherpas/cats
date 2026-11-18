import { createRoot } from 'react-dom/client';

import CatStrip from '../src/react.js';

const root = document.getElementById('root');
if (!(root instanceof HTMLElement)) throw new Error('demo: no #root element');
createRoot(root).render(<CatStrip assets="" zIndex={40} />);
