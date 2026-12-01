// Relatório gerencial do condomínio (`GET /api/v2/relatorio-condominio`): categoria x mês, como o da administradora.
// Dinheiro é texto (moneyText). A primeira coluna fica fixa e a tabela rola na horizontal; o .xlsx sai do mesmo período.
import { queryOptions, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { moneyText } from "../lib/format.js";
import { ErroApi, apiGet, urlDe } from "../lib/v2";
import type { RelatorioCondominio } from "../lib/api-v2.gen";

const PERIODOS = [["12", "Últimos 12 meses"], ["6", "Últimos 6 meses"], ["3", "Últimos 3 meses"], ["ano", "Este ano"], ["24", "Últimos 24 meses"]] as const;
const MES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];

const aaaamm = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
// `ate` é sempre o mês corrente (o servidor não aceita futuro); `de` volta N-1 meses, ou janeiro no "Este ano".
export function janela(p: string, hoje = new Date()) {
  const de = p === "ano" ? new Date(hoje.getFullYear(), 0, 1) : new Date(hoje.getFullYear(), hoje.getMonth() - (Number(p) - 1), 1);
  return { de: aaaamm(de), ate: aaaamm(hoje) };
}
const rotuloMes = (m: string) => `${MES[Number(m.slice(5)) - 1]}/${m.slice(2, 4)}`;

const relatorioQuery = (de: string, ate: string) => queryOptions({
  queryKey: ["relatorio-condominio", de, ate],
  queryFn: ({ signal }) => apiGet("/relatorio-condominio", signal, { de, ate }),
  staleTime: 0, refetchOnWindowFocus: true, networkMode: "always", gcTime: 0, // dado privado: sem tela olhando, sai do cache
  retry: (n, e) => n < 2 && e instanceof ErroApi && (e.status === 0 || e.status >= 500),
});

const Valor = ({ v, forte }: { v: string; forte?: boolean }) => (
  <td className={`num rel-v${forte ? " rel-forte" : ""}${v.startsWith("-") ? " warn" : ""}`}>{moneyText(v)}</td>
);

function Tabela({ d }: { d: RelatorioCondominio }) {
  return (
    <div className="rel-rolagem" role="region" tabIndex={0} aria-label="Relatório do condomínio por categoria e mês">
      <table className="rel-tabela">
        <thead>
          <tr><th scope="col">Conta</th>{d.meses.map((m) => <th scope="col" key={m} className="num">{rotuloMes(m)}</th>)}<th scope="col" className="num">Total</th></tr>
        </thead>
        {d.grupos.map((g) => (
          <tbody key={g.grupo}>
            <tr className="rel-grupo"><th scope="rowgroup">{g.rotulo}</th><td colSpan={d.meses.length + 1} /></tr>
            {g.contas.map((c, i) => (
              <tr key={`${c.categoria}#${i}`}>
                <th scope="row">{c.codigo && <span className="rel-cod num">{c.codigo}</span>}{c.categoria}</th>
                {c.valores.map((v, j) => <Valor key={j} v={v} />)}
                <Valor v={c.total} forte />
              </tr>
            ))}
            <tr className="rel-sub">
              <th scope="row">Subtotal {g.rotulo.toLowerCase()}</th>
              {g.subtotal.map((v, j) => <Valor key={j} v={v} forte />)}
              <Valor v={g.total} forte />
            </tr>
          </tbody>
        ))}
        <tfoot>
          <tr className="rel-res"><th scope="row">Resultado</th>{d.resultado.map((v, j) => <Valor key={j} v={v} forte />)}<Valor v={d.resultado_total} forte /></tr>
          <tr className="rel-res"><th scope="row">Saldo no fim do mês</th>{d.saldo.map((v, j) => <Valor key={j} v={v} forte />)}<td /></tr>
        </tfoot>
      </table>
    </div>
  );
}

export function Relatorio() {
  const [p, setP] = useState<string>("12");
  const { de, ate } = janela(p);
  const q = useQuery(relatorioQuery(de, ate));
  const xlsx = urlDe(`/relatorio-condominio.xlsx?de=${de}&ate=${ate}`);
  return (
    <section className="panel span-12 rel">
      <div className="rel-topo">
        <label className="rel-periodo">
          <span className="faint">Período</span>
          <select className="field" value={p} onChange={(e) => setP(e.target.value)}>
            {PERIODOS.map(([v, r]) => <option key={v} value={v}>{r}</option>)}
          </select>
        </label>
        <a className="btn btn-ghost" href={xlsx} download><i className="ph ph-download-simple" aria-hidden="true" />Baixar .xlsx</a>
      </div>
      {q.isPending ? <p role="status" className="faint">Carregando…</p>
        : q.isError ? (
          <div className="empty" role="alert">
            <p>Não deu para carregar o relatório.</p>
            <button type="button" className="btn btn-ghost retry" onClick={() => q.refetch()}>Tentar de novo</button>
          </div>
        ) : <Tabela d={q.data} />}
    </section>
  );
}
