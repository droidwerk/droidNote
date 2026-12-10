export interface TurnPatch {
  speaker_id?: string | null;
  name?: string;
  text?: string;
  apply_forward?: boolean;
}

interface TurnItem {
  id: string;
  speaker_cluster?: string | null;
}

/**
 * Chamadas de API para dar um falante a um turno inteiro pelo menu de nomes.
 * Sem "aplicar": só os trechos do turno, travados. Com "aplicar", numa voz (cluster): uma chamada
 * basta, o servidor nomeia a voz inteira e aprende a impressão vocal. Sem voz: trava o turno e o
 * último trecho preenche daqui pra frente (o servidor para no primeiro trecho já nomeado do canal).
 */
export function turnPatches(turn: TurnItem[], payload: TurnPatch): Array<[string, TurnPatch]> {
  const head = turn[0];
  if (!head) return [];
  if (!payload.apply_forward) return turn.map((item) => [item.id, { ...payload, apply_forward: false }]);
  if (head.speaker_cluster) return [[head.id, { ...payload, apply_forward: true }]];
  return turn.map((item, index) => [item.id, { ...payload, apply_forward: index === turn.length - 1 }]);
}
