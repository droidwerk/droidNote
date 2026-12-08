import type { CSSProperties } from "react";

import { useT } from "../../shared/i18n";
import { Icon, type IconName } from "../../shared/ui/Icon";
import { kindMeta } from "./advisorRules";

/** Tipo do comentário: sempre ícone, nome e cor juntos (nunca só a cor). Nas linhas da grade
 *  (.advisor-row) o ícone cai na coluna do ícone e o nome na do corpo. */
export function KindLabel({ kind }: { kind: string }) {
  const t = useT();
  const meta = kindMeta(kind);
  return (
    <span className="kind-label" style={{ "--kind": `var(${meta.color})` } as CSSProperties}>
      <Icon name={meta.icon as IconName} size={16} className="kind-icon" />
      <span className="kind-name">{t(`advisor.kind_${kind}`)}</span>
    </span>
  );
}
