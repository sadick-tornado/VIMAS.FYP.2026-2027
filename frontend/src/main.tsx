import React from 'react';
import ReactDOM from 'react-dom/client';
import '@fontsource/dm-sans/400.css';
import '@fontsource/dm-sans/500.css';
import '@fontsource/dm-sans/600.css';
import '@fontsource/dm-sans/700.css';
import '@fontsource/manrope/400.css';
import '@fontsource/manrope/500.css';
import '@fontsource/manrope/600.css';
import '@fontsource/manrope/700.css';
import '@fontsource/manrope/800.css';
import App from './App';
import './styles.css';
import {
  applyThemeToDocument,
  getThemeById,
  loadSavedThemeId,
} from './services/themes';
import {
  applyFontScaleToDocument,
  applyHighContrastToDocument,
  loadFontScale,
  loadHighContrast,
} from './services/accessibilityPrefs';
import {
  applyLocaleToDocument,
  loadSavedLocale,
} from './services/i18n';

// Hydrate theme tokens, accessibility prefs, and locale synchronously BEFORE
// the first React render so there is never an unstyled or wrong-theme frame.
applyThemeToDocument(getThemeById(loadSavedThemeId()));
applyFontScaleToDocument(loadFontScale());
applyHighContrastToDocument(loadHighContrast());
applyLocaleToDocument(loadSavedLocale());

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
