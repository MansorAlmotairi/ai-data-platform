import { Fragment, ReactNode } from "react";

/* The Saudi Riyal symbol, from the Saudi Central Bank's official file (sama.gov.sa, Saudi_Riyal_Symbol-2.svg,
   paths unchanged). Drawn in the text's own color so it follows light / dark mode. SAMA's rule: the symbol sits
   to the LEFT of the number, with a space. */

const P1 = "M699.62,1113.02h0c-20.06,44.48-33.32,92.75-38.4,143.37l424.51-90.24c20.06-44.47,33.31-92.75,38.4-143.37l-424.51,90.24Z";
const P2 = "M1085.73,895.8c20.06-44.47,33.32-92.75,38.4-143.37l-330.68,70.33v-135.2l292.27-62.11c20.06-44.47,33.32-92.75,38.4-143.37l-330.68,70.27V66.13c-50.67,28.45-95.67,66.32-132.25,110.99v403.35l-132.25,28.11V0c-50.67,28.44-95.67,66.32-132.25,110.99v525.69l-295.91,62.88c-20.06,44.47-33.33,92.75-38.42,143.37l334.33-71.05v170.26l-358.3,76.14c-20.06,44.47-33.32,92.75-38.4,143.37l375.04-79.7c30.53-6.35,56.77-24.4,73.83-49.24l68.78-101.97v-.02c7.14-10.55,11.3-23.27,11.3-36.97v-149.98l132.25-28.11v270.4l424.53-90.28Z";

export function RiyalSign({ className = "" }: { className?: string }) {
  return (
    <svg className={`riyal ${className}`} viewBox="0 0 1124.14 1256.39" role="img" aria-label="ريال سعودي" focusable="false">
      <path fill="currentColor" d={P1} /><path fill="currentColor" d={P2} />
    </svg>
  );
}

/** The same symbol as an HTML string, for chart tooltips (which are HTML, not React). */
export const RIYAL_HTML = `<svg class="riyal" viewBox="0 0 1124.14 1256.39" aria-label="ريال سعودي" style="height:.78em;width:auto;vertical-align:-.06em;fill:currentColor"><path d="${P1}"/><path d="${P2}"/></svg>`;

/** A money amount: the symbol to the LEFT of the number with a space (as SAMA's guidelines say), in both
    Arabic and English layouts. `text` is the formatted number («643.9 ألف», «1,209.50»). */
export function Money({ text }: { text: string }) {
  const rtlWord = /[؀-ۿ]/.test(text);
  return (
    <span className="money" dir="ltr">
      <RiyalSign />
      <span className="money-gap"> </span>
      <bdi dir={rtlWord ? "rtl" : "ltr"}>{text}</bdi>
    </span>
  );
}

/** Text from the server that writes the currency as «ر.س» / «SAR» after an amount: show the official symbol
    instead, to the left of the amount. */
export function RiyalText({ text }: { text: string }): ReactNode {
  if (!text || !/(ر\.س|ر\. س|\bSAR\b)/.test(text)) return text;
  const parts = text.split(/((?:[\d.,٬٫]+(?:\s*(?:ألف|مليون|مليار|K|M|B))?)\s*(?:ر\.س|ر\. س|SAR))/g);
  return parts.map((p, i) => {
    const m = p.match(/^([\d.,٬٫]+(?:\s*(?:ألف|مليون|مليار|K|M|B))?)\s*(?:ر\.س|ر\. س|SAR)$/);
    return m ? <Money key={i} text={m[1].trim()} /> : <Fragment key={i}>{p}</Fragment>;
  });
}
