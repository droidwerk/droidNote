import { useEffect, useState } from "react";

import { api } from "../../shared/api/client";

/** Nome de quem fala no microfone. undefined: ainda buscando; null: ninguém, ou o pedido falhou. */
export function useMicName(): string | null | undefined {
  const [mic, setMic] = useState<string | null | undefined>(undefined);

  useEffect(() => {
    let alive = true;
    Promise.all([api.getSettings(), api.people()])
      .then(([settings, people]) => alive && setMic(people.find((item) => item.id === settings.self_person_id)?.name ?? null))
      .catch(() => alive && setMic(null));
    // Pedido preso não segura a tela: depois de um instante vale "ninguém". Se o nome chegar depois, ele entra.
    const fallback = window.setTimeout(() => setMic((current) => (current === undefined ? null : current)), 1500);
    return () => {
      alive = false;
      window.clearTimeout(fallback);
    };
  }, []);

  return mic;
}
