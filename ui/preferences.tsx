import { t, useI18n, getLang, getTheme, setLang, setTheme, parseLang, parseTheme, themes, langs, type Lang } from "./i18n";

const themeNames = { auto: "Otomatis", light: "Terang", dark: "Gelap" };
const langNames: Record<Lang, string> = { id: "Bahasa Indonesia", en: "English" };

/** Theme and language pickers; the choice is stored in this browser only. */
export function Preferences() {
  useI18n();
  return (
    <span className="prefs">
      <select aria-label={t("Tema")} value={getTheme()} onChange={(e) => setTheme(parseTheme(e.target.value))}>
        {themes.map((v) => <option key={v} value={v}>{t(themeNames[v])}</option>)}
      </select>
      <select aria-label={t("Bahasa")} value={getLang()} onChange={(e) => setLang(parseLang(e.target.value))}>
        {langs.map((v) => <option key={v} value={v}>{langNames[v]}</option>)}
      </select>
    </span>
  );
}
