import type { SetupPlan } from "../../shared/api/types";

/** PC fraco para os modelos locais: menos de 8 GB de RAM livre (o corte de settings.localExpectHint)
 *  ou nenhuma placa NVIDIA (vram_gb vem do nvidia-smi; 0 = sem placa). RAM não medida (0) não conta. */
export function isWeakPc(plan: Pick<SetupPlan, "free_ram_gb" | "vram_gb">): boolean {
  const free = plan.free_ram_gb ?? 0;
  return (free > 0 && free < 8) || (plan.vram_gb ?? 0) <= 0;
}
