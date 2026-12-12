import { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { RiyalText } from "./Riyal";

export function Spinner({ label }: { label?: string }) {
  return <div className="spinner-row"><span className="spinner" aria-hidden />{label && <span>{label}</span>}</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="alert danger" role="alert">{error instanceof Error ? error.message : String(error)}</div>;
}

export function StatusBadge({ status }: { status: string }) {
  const { t } = useTranslation();
  return <span className={`badge status-${status}`}>{t(`status.${status}`)}</span>;
}

export function Card({ title, actions, children, className = "" }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && <div className="card-head">{title && <h3>{title}</h3>}{actions}</div>}
      {children}
    </section>
  );
}

/** Numbers and codes stay left-to-right inside Arabic text. */
export function Ltr({ children }: { children: ReactNode }) {
  // a value with a word in it ("2.39 يوم") follows that word's direction; pure numbers stay LTR
  const text = Array.isArray(children) ? children.join("") : String(children ?? "");
  return /[؀-ۿ]/.test(text) ? <bdi>{children}</bdi> : <bdi dir="ltr">{children}</bdi>;
}

/** Wrap a value for i18n interpolation so it stays left-to-right inside a sentence. */
export const iso = (v: unknown) => `⁦${v}⁩`;

export function DataTable({ columns, rows, total, offset, limit, onPage }: {
  columns: string[]; rows: unknown[][]; total?: number; offset?: number; limit?: number; onPage?: (offset: number) => void;
}) {
  const { t } = useTranslation();
  const show = (v: unknown) => (v === null || v === undefined ? <span className="muted">—</span> : String(v));
  return (
    <div>
      <div className="table-wrap">
        <table className="data">
          <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>{r.map((v, j) => <td key={j} className={typeof v === "number" ? "num" : ""}>{show(v)}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      {onPage && total !== undefined && limit !== undefined && offset !== undefined && total > limit && (
        <div className="pager">
          <button className="btn small" disabled={offset === 0} onClick={() => onPage(Math.max(0, offset - limit))}>{t("common.prev")}</button>
          <span><Ltr>{(offset + 1).toLocaleString()}–{Math.min(offset + limit, total).toLocaleString()}</Ltr> {t("common.of")} <Ltr>{total.toLocaleString()}</Ltr></span>
          <button className="btn small" disabled={offset + limit >= total} onClick={() => onPage(offset + limit)}>{t("common.next")}</button>
        </div>
      )}
    </div>
  );
}

/** Render backend text where numbers are wrapped in isolates: LRI…PDI = left-to-right ("+7.5%"),
 *  FSI…PDI = follows its own first strong letter ("2.39 يوم"). */
export function RichText({ text }: { text: string }) {
  const parts = text.split(/([⁦⁨][^⁩]*⁩)/g);
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith("⁦") && !/[؀-ۿ]/.test(p) ? <bdi key={i} dir="ltr" className="num-inline">{p.slice(1, -1)}</bdi>
          : /^[⁦⁨]/.test(p) ? <bdi key={i} className="num-inline"><RiyalText text={p.slice(1, -1)} /></bdi>
            : <span key={i}><RiyalText text={p} /></span>,
      )}
    </>
  );
}
