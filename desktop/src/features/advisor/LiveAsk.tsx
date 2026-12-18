import { useId, useState } from "react";

import { api, askChat } from "../../shared/api/client";
import type { AdvisorComment } from "../../shared/api/types";
import { useI18n } from "../../shared/i18n";
import { AiThinking } from "../../shared/ui/AiThinking";
import { Icon } from "../../shared/ui/Icon";
import { Markdown } from "../../shared/ui/Markdown";
import { AdvisorList } from "./AdvisorList";
import {
  capsuleComments,
  liveAskBody,
  liveChatKey,
  QUICK_ASKS,
  readLiveChat,
  refusedAsk,
  saveLiveChat,
  type AdvisorMode,
} from "./advisorRules";

const store = (): Storage | undefined => (typeof sessionStorage === "undefined" ? undefined : sessionStorage);

/** Perguntas sobre a gravação em andamento: bolha e tela da gravação.
 *  Só o envio do formulário e o clique num atalho perguntam; nada pergunta sozinho.
 *  "Ponto de apoio" chama o Conselheiro agora e mostra os cartões; só aparece com ele ligado e disponível. */
export function LiveAsk({
  sessionId,
  mode,
  listShown = false,
  canCheck = false,
  capsule = false,
}: {
  sessionId: string | null;
  mode: AdvisorMode;
  /** Outra lista de comentários já está à vista no mesmo painel (mostra o aviso "Podem errar."). */
  listShown?: boolean;
  /** Disponibilidade "ok": só então aparece "Ponto de apoio" (fecha sem o valor). */
  canCheck?: boolean;
  /** Bolha sobre a chamada: o resultado segue as regras da bolha (capsuleComments, capsuleText). */
  capsule?: boolean;
}) {
  const { t, locale } = useI18n();
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [asking, setAsking] = useState(false);
  const [refused, setRefused] = useState(false);
  const [noted, setNoted] = useState<AdvisorComment[] | null>(null);
  const [noteFail, setNoteFail] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const hintId = useId();

  async function check() {
    if (checking) return;
    setChecking(true);
    setNoteFail(null);
    setNoted(null);
    try {
      const { comments } = await api.checkAdvisor();
      setNoted(capsule ? capsuleComments(comments) : comments);
    } catch (err) {
      // 409 (fora da gravação ou desligado) vem com o código fixo: para a pessoa é "nada agora".
      const message = err instanceof Error ? err.message : "";
      if (message === "advisor_unavailable") setNoted([]);
      else setNoteFail(message || t("chat.fail"));
    } finally {
      setChecking(false);
    }
  }

  async function ask(text: string, typed: boolean) {
    const cleaned = text.trim();
    if (!cleaned || asking || !sessionId) return;
    const before = answer;
    setAsking(true);
    setRefused(false);
    setNoted(null);
    setNoteFail(null);
    setAnswer("");
    setQuestion("");
    try {
      // Uma conversa por gravação, mesmo depois de fechar e abrir a bolha.
      const chatId = readLiveChat(store(), sessionId);
      const result = await askChat(liveAskBody(cleaned, chatId, sessionId, locale), (token) =>
        setAnswer((current) => current + token),
      );
      saveLiveChat(store(), sessionId, result.chat.id);
      // O backend corta citações empilhadas: o texto gravado substitui o que veio em tokens.
      setAnswer(result.message.content);
    } catch (err) {
      const restored = refusedAsk(err, before, cleaned, typed);
      if (restored) {
        // Outra pergunta em andamento (bolha ou outra janela): nada se perde.
        setRefused(true);
        setAnswer(restored.answer);
        setQuestion(restored.question);
      } else {
        // Conversa apagada na tela do chat: a próxima pergunta abre outra.
        if ((err as { status?: unknown } | null)?.status === 404) store()?.removeItem(liveChatKey(sessionId));
        setAnswer(err instanceof Error ? err.message : t("chat.fail"));
      }
    } finally {
      setAsking(false);
    }
  }

  return (
    <div className="mini-ask">
      {!sessionId ? <p className="mini-empty">{t("mini.askNeedsSession")}</p> : null}
      {sessionId && !answer && !asking ? (
        <div className="mini-quick">
          {QUICK_ASKS.map((id) =>
            id === "support" ? (
              mode !== "off" && canCheck ? (
                <button
                  key={id}
                  type="button"
                  className="chip"
                  disabled={checking}
                  title={t("mini.askHint_support")}
                  aria-describedby={hintId}
                  onClick={() => void check()}
                >
                  {t("mini.askLabel_support")}
                  <span id={hintId} hidden>
                    {t("mini.askHint_support")}
                  </span>
                </button>
              ) : null
            ) : (
              <button key={id} type="button" className="chip" onClick={() => void ask(t(`mini.ask_${id}`), false)}>
                {t(`mini.askLabel_${id}`)}
              </button>
            ),
          )}
        </div>
      ) : null}
      {checking ? <AiThinking compact lines={2} steps={[t("ai.listenBack"), t("ai.answer")]} /> : null}
      {noted ? (
        noted.length ? (
          <AdvisorList compact capsule={capsule} note={!listShown} comments={noted} />
        ) : (
          <p className="mini-empty" role="status">
            {t("advisor.nothingNow")}
          </p>
        )
      ) : null}
      {noteFail ? (
        <p className="mini-empty" role="alert">
          {noteFail}
        </p>
      ) : null}
      {asking && !answer ? <AiThinking compact lines={3} steps={[t("ai.listenBack"), t("ai.answer")]} /> : null}
      {answer ? (
        <div className="mini-answer" aria-live="polite">
          <Markdown text={answer} />
          {!asking ? (
            <button
              type="button"
              className="mini-link"
              onClick={() => {
                setAnswer("");
                setNoted(null);
                setNoteFail(null);
              }}
            >
              {t("mini.askAgain")}
            </button>
          ) : null}
        </div>
      ) : null}
      {refused ? (
        <p className="mini-empty" role="status">
          {t("advisor.askBusy")}
        </p>
      ) : null}
      <form
        className="mini-ask-form"
        onSubmit={(event) => {
          event.preventDefault();
          void ask(question, true);
        }}
      >
        <input
          className="mini-note"
          value={question}
          disabled={!sessionId || asking}
          placeholder={t("mini.askPlaceholder")}
          aria-label={t("mini.askPlaceholder")}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <button type="submit" className="mini-send" disabled={!question.trim() || asking || !sessionId} aria-label={t("chat.send")}>
          <Icon name="arrow" size={14} />
        </button>
      </form>
    </div>
  );
}
