import { DetailPanel, MetadataList } from "../../../components/shared/DetailPanel";
import { SectionHeader } from "../../../components/shared/PageHeader";
import { QueryState } from "../../../components/shared/States";
import { MetricCard } from "../../../components/shared/MetricCard";
import type { ExperimentResult } from "../../api";
import { useTranslation } from "react-i18next";
export function ResultPanel({
  query,
}: {
  query: { isLoading: boolean; error: Error | null; data: ExperimentResult | null | undefined };
}) {
  const { t } = useTranslation();
  return (
    <DetailPanel title={t("Experiment result")} description={t("Structured metrics and references to externally owned artifacts.")}>
      <QueryState query={query} emptyTitle={t("No result recorded for this run")}>
        {(result) =>
          result ? (
            <div className="space-y-5">
              <MetadataList items={[{ label: t("Result ID"), value: <span className="font-mono text-xs">{result.result_id}</span> }]} />
              <div>
                <SectionHeader title={t("Metrics")} />
                {result.metrics.length ? (
                  <div className="grid gap-2 sm:grid-cols-2">
                    {result.metrics.map(([name, value]) => (
                      <MetricCard key={name} label={name} value={new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 }).format(value)} />
                    ))}
                  </div>
                ) : <p className="text-xs text-muted">{t("No metrics recorded.")}</p>}
              </div>
              <div>
                <SectionHeader title={t("Artifact references")} />
                {result.artifacts.length ? (
                  <ul className="space-y-2">
                    {result.artifacts.map((artifact, index) => (
                      <li key={`${artifact.artifact_type}:${artifact.artifact_id}:${artifact.version}:${index}`} className="grid gap-1 border-t border-line/70 pt-2 text-xs sm:grid-cols-3">
                        <span className="text-muted">{artifact.artifact_type}</span>
                        <span className="font-mono text-ink">{artifact.artifact_id}</span>
                        <span className="font-mono text-muted">{artifact.version}</span>
                      </li>
                    ))}
                  </ul>
                ) : <p className="text-xs text-muted">{t("No artifacts linked.")}</p>}
              </div>
            </div>
          ) : <p className="text-sm text-muted">{t("No completed result is available for this run.")}</p>
        }
      </QueryState>
    </DetailPanel>
  );
}
