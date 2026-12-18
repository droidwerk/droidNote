# Privacidade no DroidNote

[English](PRIVACY.md) · Versão 2.8 · Atualizado em 18 de dezembro de 2026

O DroidNote roda no seu computador. Esta página diz o que fica nele, o que sai, quando sai e como desligar.

## O que fica no computador

- Áudio (o arquivo WAV é opcional), transcrição, atas, anotações, tarefas, mapas mentais e comentários do Conselheiro ficam na pasta de dados do DroidNote, neste computador. Durante uma gravação, os últimos comentários do Conselheiro também vão para a OpenAI quando você pergunta no Chat (veja abaixo).
- Quando você dá nome a uma voz, o DroidNote guarda um registro dessa voz para reconhecer a pessoa nas próximas gravações. Esse registro não sai do computador.
- A chave da OpenAI e o link da agenda, se você usar, ficam neste computador. No Windows, ficam cifrados pelo próprio Windows. Em outros sistemas, ficam na pasta de dados sem essa cifra.
- Não há conta nem cadastro. A DroidWerk não recebe o conteúdo das suas reuniões nem a sua chave.
- Com o motor Modelos locais, áudio e texto das reuniões não saem do computador. Se depois você ligar a OpenAI, textos dessas reuniões podem ir para ela quando o app os consulta: no Chat, na ata, na conferência de tarefas e no Conselheiro.

## O que sai e quando

**Só com o motor OpenAI, que você escolhe e usa com a sua chave.** Vão para a OpenAI, fora do Brasil:

- o áudio, para transcrever, mesmo sem salvar o WAV;
- trechos de transcrições e atas desta e de outras reuniões, com os nomes de quem fala, o título e a data, para escrever a ata, conferir tarefas e responder no Chat; durante uma gravação, o Chat também envia os últimos 10 minutos da conversa, com os nomes de quem fala, e os últimos comentários do Conselheiro;
- as tarefas abertas, com o nome do responsável;
- as suas anotações e o que você escreve no Chat;
- o que você junta à conversa ou ao Chat: trechos de documentos, de páginas da web e de vídeos do YouTube, e as imagens;
- o título e os tópicos do mapa mental, quando você pede para reorganizá-lo;
- nomes do seu cadastro de pessoas, quando o app usa o texto para descobrir quem falou.

**Conselheiro.** Vem desligado e só funciona com o motor OpenAI. Com ele ligado, durante a reunião, ele consulta a OpenAI quando alguém faz uma pergunta a você, quando você hesita ("não lembro"), quando alguém diz um número, data ou valor, quando uma pergunta fica sem resposta, quando você clica em "Ponto de apoio" e, a cada 3 minutos, para rever o assunto. Até 120 consultas por reunião. Em cada consulta vão para a OpenAI:

- os últimos minutos do texto da conversa (até 8), com quem falou mostrado como códigos ([VOCÊ], [P1]...), não como nomes;
- um resumo curto desta reunião (assunto, decisões, dados e pontos em aberto), escrito pelo próprio Conselheiro e reenviado na consulta seguinte. Ele fica só na memória do app durante a gravação e não é salvo;
- até 4 trechos (900 caracteres cada) dos documentos desta gravação e dos Chats focados nela, escolhidos pelo assunto; o nome do documento não vai, só um código ([doc1]);
- até 6 trechos (400 caracteres cada) de reuniões anteriores, escolhidos pelo assunto: decisões, atas, tarefas e falas, inclusive de reuniões gravadas com modelos locais, com o tipo do trecho e a data da reunião. Não vão o título, a pasta nem quem falou;
- até 5 tarefas abertas desta série de reuniões, sem o nome do responsável;
- os últimos 4 comentários que ele já mostrou nesta reunião;
- o tom escolhido e o texto das suas instruções do Conselheiro (até 500 caracteres).

Em todos esses itens, nomes do seu cadastro de pessoas são trocados por códigos numerados ([P1], [P2]...), e valores em dinheiro e números longos por [valor1], [número1]... O mesmo nome ou valor recebe o mesmo código nesta reunião e nos trechos de reuniões anteriores. O mapa de volta para os nomes e valores reais fica neste computador, para mostrar o comentário. Um nome que não está no cadastro pode ir junto. Trechos com palavras de saúde, religião, política, sindicato ou vida sexual são barrados por uma lista de palavras. A lista não pega tudo.

**Pesquisar na internet.** Vem desligada. Com ela ligada, o Conselheiro só pesquisa fatos públicos de fora das suas reuniões, como lei, norma, versão de produto ou especificação técnica. Ele escreve uma pergunta curta e a envia à OpenAI, que pesquisa na internet a partir dela. A pergunta não é enviada se tiver nome do seu cadastro, código de pessoa, valor em dinheiro, número longo, link ou palavra de saúde, religião, política, sindicato ou vida sexual. O DroidNote não sabe se o assunto é interno: nome de empresa, cliente ou projeto pode ir junto.

**Outras conexões, sem conteúdo de reunião.** Ao abrir, o app consulta o GitHub para saber se há versão nova. Na instalação, baixa modelos do Hugging Face e do Ollama. Se você usar a agenda ou colar um link, o app lê esse endereço. Como em todo acesso à internet, esses serviços veem o seu endereço IP.

## O que a OpenAI faz com o que recebe

O DroidNote não é o provedor do modelo. Vale a [política de privacidade da OpenAI](https://openai.com/policies/privacy-policy) e os termos dela.

Segundo a [página da OpenAI sobre dados da API](https://developers.openai.com/api/docs/guides/your-data), lida em 8 de dezembro de 2026: por padrão, os dados enviados à API não são usados para treinar os modelos dela; e ela pode guardar dados em registros de monitoramento de abuso por até 30 dias. Isso é o que a OpenAI diz e pode mudar. Confira a página dela.

Apagar algo no DroidNote não apaga o que já foi enviado à OpenAI.

## Quem é responsável

Você decide o que gravar, para quê e com qual motor. Por isso, quem responde pelos dados da reunião é quem grava: você, ou a organização para a qual você grava. A DroidWerk fornece o programa e não recebe esses dados.

## As outras pessoas da reunião

O DroidNote não avisa ninguém. Avisar é dever seu, antes de gravar: diga que a conversa é gravada e transcrita, para quê e, com a OpenAI, que áudio e texto vão para fora do Brasil. Quem não quiser ser gravado deve poder dizer não.

O botão "Aviso" copia um texto pronto para colar no chat da reunião. Com o Conselheiro ligado, o texto já leva a frase sobre ele. Se você salva a voz de alguém, conte isso à pessoa.

Se alguém pedir para ver, corrigir ou apagar o que você gravou, o pedido é para você.

## Como desligar

- Tudo o que vai para a OpenAI: escolha Modelos locais em Preferências, Transcrição.
- Conselheiro: Preferências, Conselheiro, modo Desligado.
- Pesquisa na internet: a chave "Pesquisar na internet", em Preferências, Conselheiro.
- Gravação automática pela agenda: Preferências, Reuniões.
- Consulta de versão nova: não tem chave. Sem internet, ela não acontece.

## Como apagar

- Uma conversa apagada vai para a Lixeira e sai de vez depois de 30 dias, com o app aberto. "Apagar de vez" tira na hora a transcrição, a ata, as notas, as tarefas e o áudio.
- Em Preferências, Reuniões, você define um prazo para apagar áudio e transcrição antigos. O app apaga enquanto está aberto.
- "Esquecer voz" apaga o registro de voz de uma pessoa.
- No Windows, ao desinstalar, marque a opção de apagar os dados do app.
- Apagar aqui não apaga o que já foi enviado à OpenAI.

## Contato

Dúvidas sobre esta página ou sobre o que o DroidNote faz com os dados: abra um relato na [página de Issues do repositório](https://github.com/droidwerk/droidNote/issues).

Essa página é pública. Não cole nela conteúdo de reunião, sua chave nem dado de outra pessoa.

Sobre o que a OpenAI faz com os dados, fale com a OpenAI pela política de privacidade dela.

---

Texto revisado por um assistente de IA de conformidade da DroidWerk. Revisão por advogado pendente.
