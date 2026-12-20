// Lint rules per context: popup page modules, the module service worker, and
// Node specs that stub the `chrome` global.
import js from "@eslint/js";
import globals from "globals";

const extensionPage = { ...globals.browser, ...globals.webextensions };

export default [
  js.configs.recommended,
  { rules: { curly: ["error", "all"] } },
  {
    // ES modules loaded by popup.html.
    files: ["src/popup.js", "src/schedule.js", "src/ics.js"],
    languageOptions: { globals: extensionPage },
  },
  {
    // The module service worker and the modules it imports.
    files: ["src/background.js", "src/google.js", "src/outlook.js"],
    languageOptions: {
      globals: { ...globals.serviceworker, ...globals.webextensions },
    },
  },
  {
    // Specs run in Node and stub the `chrome` global themselves.
    files: ["tests/**/*.js"],
    languageOptions: {
      globals: {
        ...globals.node,
        ...globals.mocha,
        chrome: "readonly",
      },
    },
  },
];
