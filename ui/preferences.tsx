import { t, useI18n, getLang, setLang, setTheme, type Lang, langs } from "./i18n";
import { Icon } from "./icons";

const langNames: Record<Lang, string> = { id: "Bahasa Indonesia", en: "English" };

function FlagID() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 16" width="22" height="15">
      <rect width="24" height="8" fill="#ce1126" />
      <rect y="8" width="24" height="8" fill="#fff" />
    </svg>
  );
}

function FlagEN() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 16" width="22" height="15">
      <rect width="24" height="16" fill="#012169" />
      <path d="M0 0l24 16M24 0L0 16" stroke="#fff" strokeWidth="3" />
      <path d="M12 0v16M0 8h24" stroke="#fff" strokeWidth="5" />
      <path d="M12 0v16M0 8h24" stroke="#c8102e" strokeWidth="3" />
    </svg>
  );
}

/** Theme and language toggle icons; the choice is stored in this browser only. */
export function Preferences() {
  useI18n();
  const dark = typeof document !== "undefined" && document.documentElement.classList.contains("dark");
  const nextLabel = dark ? t("Ganti ke mode terang") : t("Ganti ke mode gelap");
  return (
    <span className="prefs">
      <button
        type="button"
        className="pref-icon"
        aria-label={nextLabel}
        title={nextLabel}
        onClick={() => setTheme(dark ? "light" : "dark")}
      >
        <Icon name={dark ? "sun" : "moon"} />
      </button>
      <span className="lang-flags" role="group" aria-label={t("Bahasa")}>
        {langs.map((value) => (
          <button
            key={value}
            type="button"
            className={"pref-flag" + (getLang() === value ? " on" : "")}
            aria-label={langNames[value]}
            title={langNames[value]}
            aria-pressed={getLang() === value}
            onClick={() => setLang(value)}
          >
            {value === "id" ? <FlagID /> : <FlagEN />}
          </button>
        ))}
      </span>
    </span>
  );
}
