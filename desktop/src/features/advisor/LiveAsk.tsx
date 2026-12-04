import { useState } from "react";

import { askChat } from "../../shared/api/client";
import { useI18n } from "../../shared/i18n";
import { AiThinking } from "../../shared/ui/AiThinking";
import { Icon } from "../../shared/ui/Icon";
import { Markdown } from "../../shared/ui/Markdown";
import { refusedAsk, type AdvisorMode } from "./advisorRules";

const QUICK_ASKS = ["sofar", "decided", "missed", "suggest"] as const;

/** Perguntas sobre a gravação em andamento: bolha e tela da gravação.
 *  Só o envio do formulário e o clique num atalho perguntam; nada pergunta sozinho.
 *  `mode` ainda não muda nada na S1: a S2 usa para o primeiro atalho. */
export function LiveAsk({ sessionId }: { sessionId: string | null; mode: AdvisorMode }) {
  const { t, locale } = useI18n();
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [asking, setAsking] = useState(false);
  const [chatId, setChatId] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);

  async function ask(text: string, typed: boolean) {
    const cleaned = text.trim();
    if (!cleaned || asking || !sessionId) return;
    const before = answer;
    setAsking(true);
    setRefused(false);
    setAnswer("");
    setQuestion("");
    try {
      const result = await askChat(
        { message: cleaned, chat_id: chatId, session_id: sessionId, ui_language: locale },
        (token) => setAnswer((current) => current + token),
      );
      setChatId(result.chat.id);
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
          {QUICK_ASKS.map((id) => (
            <button key={id} type="button" className="chip" onClick={() => void ask(t(`mini.ask_${id}`), false)}>
              {t(`mini.askLabel_${id}`)}
            </button>
          ))}
        </div>
      ) : null}
      {asking && !answer ? <AiThinking compact lines={3} steps={[t("ai.listenBack"), t("ai.answer")]} /> : null}
      {answer ? (
        <div className="mini-answer" aria-live="polite">
          <Markdown text={answer} />
          {!asking ? (
            <button type="button" className="mini-link" onClick={() => setAnswer("")}>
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
