import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import ar from "./locales/ar";
import en from "./locales/en";
import type { Lang } from "./api";

const saved = (() => {
  try { return localStorage.getItem("lang"); } catch { return null; }
})();
const initial: Lang = saved === "en" ? "en" : "ar";

i18n.use(initReactI18next).init({
  resources: { ar: { translation: ar }, en: { translation: en } },
  lng: initial,
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});

export function applyDirection(lang: string) {
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
  document.title = i18n.t("app.title");
}

i18n.on("languageChanged", (lng) => {
  applyDirection(lng);
  try { localStorage.setItem("lang", lng); } catch { /* private mode */ }
});
applyDirection(initial);

export default i18n;
