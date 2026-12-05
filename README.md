# ChatCDC

Assistente de perguntas sobre o Código de Defesa do Consumidor (Lei nº 8.078/1990).
Monólito FastAPI com interface Pug (renderizada via pypugjs), SQLite, ChromaDB e modelos locais no Ollama.
Nenhuma API externa de IA é usada.

<p align="center">
  <img src="./docs/tela.png" alt="ChatCDC" />
</p>

## Estrutura

```
app.py            FastAPI: rotas, validação (Pydantic), mapeamento de erros, interface
rag.py            Download, parsing, embeddings, recuperação, prompts e geração
db_relacional.py  SQLite: sessões, mensagens e registros de ingestão
db_vetorial.py    ChromaDB: coleção do CDC (cosseno, ids estáveis)
views/index.pug   Interface única (CSS e JS embutidos)
eval/             Conjunto de avaliação e script de Recall@K / Precision@K
tests/            Testes unitários, de API e de integração (opcional)
data/             Gerado: chatcdc.db, chroma/, documents/l8078compilado.html
```

## Interface e CSS

- Tokens do documento de UI/UX em `static/css/src/app.css` (tema daisyUI `chatcdc`).
- daisyUI 5.8.3 vendorizado em `vendor/daisyui/` (sem Node.js em produção).
- O CSS final `static/css/app.css` é gerado com o Tailwind standalone CLI (versão em `tools/TAILWIND_VERSION`):

  ```bash
  ./scripts/build_css.sh
  ```

  Rode novamente sempre que mudar classes em `views/` ou `static/js/`. O binário é baixado para `tools/bin/` e não é versionado.
- Componentes Pug em `views/components/` (mixins `app_header`, `empty_state`, `chat_composer`).
- Componentes JavaScript em `static/js/components.js` (bolhas, cartões de dispositivo, avisos); controlador em `static/js/chat.js`.
- Textos da API sempre entram com `textContent`, nunca como HTML.

## Requisitos

- Python 3.11 ou superior (o projeto foi validado com Python 3.14 no macOS).
- [Ollama](https://ollama.com) em execução localmente.
- Cerca de 4 GB de disco para os modelos e acesso à internet apenas para baixar o CDC.

## Instalação

### macOS

```bash
cd chatcdc
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # depois edite ADMIN_TOKEN
```

Instale o Ollama (`brew install ollama` ou o aplicativo oficial) e baixe os modelos:

```bash
ollama pull embeddinggemma-2:270m
ollama pull gemma3:4b
```

### Linux

```bash
cd chatcdc
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
curl -fsSL https://ollama.com/install.sh | sh
ollama pull embeddinggemma-2:270m
ollama pull gemma3:4b
```

Se o Ollama não estiver em `localhost:11434`, defina `OLLAMA_HOST` no `.env`.

## Execução

```bash
source .venv/bin/activate
uvicorn app:app --host 127.0.0.1 --port 8000
```

Abra http://127.0.0.1:8000. Se a porta 8000 estiver ocupada, use outra (`--port 8765`).

Endpoints:

| Método | Caminho | Descrição |
|---|---|---|
| GET | `/` | Interface de chat |
| GET | `/health` | Status, acesso ao Ollama e número de artigos indexados |
| POST | `/admin/ingest/cdc` | Baixa, processa e indexa o CDC (exige `X-Admin-Token`) |
| POST | `/chat` | Envia uma pergunta (`session_id` e `use_cache` opcionais) |
| POST | `/chat/stream` | O mesmo, em NDJSON: eventos `status`, `token`, `done` ou `error` |
| GET | `/history/{session_id}` | Histórico de uma sessão |
| GET | `/sessions` | Lista as conversas, pela atividade mais recente |
| POST | `/sessions` | Cria uma conversa (título opcional) |
| PATCH | `/sessions/{session_id}` | Renomeia (1 a 80 caracteres) |
| DELETE | `/sessions/{session_id}` | Exclui a conversa e suas mensagens |

A interface cria a conversa na primeira pergunta e permite buscar, renomear e excluir.
Não há autenticação: qualquer pessoa com acesso ao endereço vê e apaga as conversas. Use apenas em `127.0.0.1`.

Ícones próprios ficam em `static/icons.svg` (sprite) e `static/favicon.svg`.

## Ingestão do CDC

Com o servidor rodando e `ADMIN_TOKEN` definido no `.env`:

```bash
curl -X POST http://127.0.0.1:8000/admin/ingest/cdc \
  -H "X-Admin-Token: SEU_TOKEN"
```

Para forçar a reindexação completa: envie `{"force": true}` no corpo.

Comportamento:

- O HTML oficial é salvo em `data/documents/l8078compilado.html`.
- O SHA-256 do arquivo é comparado ao da última ingestão. Se não mudou, nada é reprocessado.
- Cada artigo tem um id estável (`cdc-art-26`, `cdc-art-42-A`…). Reindexar substitui, não duplica.
- Artigos cujo texto não mudou não são reembeddados (compara-se o hash do texto).
- Artigos que sumiram da fonte são removidos do índice.
- Se a fonte trouxer menos de 100 artigos (o CDC tem 130), a ingestão falha, para não indexar uma página com layout inesperado.

### Como o texto é tratado

- Cada artigo é uma unidade: o texto inclui seus parágrafos (§), incisos e alíneas, e o título/capítulo fica em `location`.
- Artigos com sufixo (`36-A`, `54-A`…`54-G`, `104-A`…`104-C`) são identificados.
- Trechos riscados na fonte (`<s>`, `<strike>`, `<del>`) **não** entram no texto indexado; são registrados em `status_notes`.
- Status derivado apenas de marcações do texto oficial:
  - `vigente`: sem marcações.
  - `vigente_com_marcacoes`: contém veto parcial, redação alterada, dispositivo incluído ou trecho riscado. Deve ser conferido no texto oficial.
  - `vetado`: o artigo inteiro é "(Vetado)".
  - `revogado`: indicado como "(Revogado)".
- Na resposta, o status aparece junto de cada dispositivo.

## Fontes

| Chave | Norma | Ingestão |
|---|---|---|
| `cdc` | Lei nº 8.078/1990 | `POST /admin/ingest/cdc` |
| `dec7962` | Decreto nº 7.962/2013 (comércio eletrônico) | `POST /admin/ingest/dec7962` |

Artigos de decreto têm a norma no identificador (`Art. 5 (Decreto 7.962/2013)`). Cada ingestão só substitui ou remove os artigos da própria fonte. O sistema não verifica se um decreto foi alterado ou revogado por norma posterior além das marcações da própria página.

## Catálogo canônico de dispositivos

A tabela `provisions` no SQLite é a fonte da verdade para texto, status, localização e fonte de cada artigo. Cada linha tem uma `version`: o id da ingestão que alterou o texto pela última vez.

- Na recuperação, um resultado do ChromaDB só é usado se o catálogo tiver o mesmo artigo com o mesmo hash de texto. Divergências são descartadas e não podem ser citadas.
- O texto e o status exibidos ao usuário vêm sempre do catálogo, não dos metadados do vetor.

## Cache de respostas

Perguntas idênticas (ignorando maiúsculas e espaços) são respondidas pela tabela `answer_cache` do SQLite, sem chamar os modelos. A chave inclui a versão da ingestão, os modelos, os prompts, `top_k` e o limiar; uma nova ingestão limpa o cache. Não há cache por similaridade: perguntas parecidas podem ter respostas jurídicas diferentes. Limite de 500 entradas. "Gerar novamente" ignora o cache. Excluir uma conversa não remove entradas do cache.

Cada pergunta é respondida de forma independente: o histórico da conversa não é enviado ao modelo.

## Busca: trechos e glossário

- Cada artigo é indexado inteiro e também por parágrafo/inciso. A busca devolve artigos distintos, pelo melhor trecho de cada um.
- `concepts.json` liga termos do dia a dia a artigos (ex.: "nome sujo" → Art. 43). Até 2 artigos do glossário entram primeiro na lista e dispensam o limite de distância; o portão de relevância continua valendo. A correspondência é por palavra inteira, sem diferenciar acentos. Edite o arquivo e reinicie o app.
- O glossário só cobre o que foi escrito nele. Ao incluir termos, acrescente também perguntas à avaliação, de preferência de usuários reais.

## Como uma pergunta é respondida

1. Embedding da pergunta com o prefixo de consulta do EmbeddingGemma.
2. Busca dos `CHATCDC_TOP_K` artigos mais próximos (distância cosseno).
3. **Portão 1 (distância):** se o melhor resultado estiver acima de `CHATCDC_MAX_DISTANCE`, recusa sem chamar o modelo generativo.
4. **Portão 2 (relevância):** o Gemma 3 responde SIM ou NAO à pergunta "o texto trata diretamente do assunto?" (temperatura 0). Qualquer resposta que não comece com SIM resulta em recusa.
5. Geração da resposta com `gemma3:4b` (temperatura 0,1), com instruções para citar apenas os artigos do contexto.
6. Verificação: artigos citados na resposta que não foram recuperados são listados em `unverified_citations`.
7. A resposta e os dispositivos literais são gravados no SQLite.

Na interface, a resposta do modelo aparece como **"interpretação gerada por IA"**, e os dispositivos aparecem separadamente como **"Texto literal do CDC"**, com status e link para a fonte oficial.

## Testes

```bash
# Unitários, de API e de banco (não precisam do Ollama)
.venv/bin/python -m pytest -q

# Integração: exige Ollama com os dois modelos e o CDC indexado
CHATCDC_INTEGRATION=1 .venv/bin/python -m pytest -m integration -q
```

## Avaliação

O conjunto está em `eval/dataset.json`: 16 perguntas com artigos conhecidos como fundamento e 3 fora do escopo do CDC.

```bash
.venv/bin/python -m eval.run_eval              # só recuperação (rápido)
.venv/bin/python -m eval.run_eval --generate   # também gera respostas (mais de 10 min em CPU)
```

Resultados são gravados em `eval/results.json`.

Métricas (K = 4, conjunto de 19 perguntas; o resultado de cada execução aparece no `results.json`):

- **Recall@K**: fração dos artigos esperados que aparecem entre os K recuperados.
- **Precision@K**: fração dos K recuperados que são esperados. Com um único artigo esperado, o teto é 1/K = 0,25.
- **Recusa fora do escopo**: fração das perguntas fora do CDC que foram recusadas pelo pipeline completo.
- **Recusa indevida**: fração das perguntas dentro do CDC que foram recusadas.
- **Citações conferidas**: fração das respostas cujos artigos citados estão entre os recuperados.

Faithfulness (fidelidade ao contexto) e relevância da resposta **não são medidas automaticamente**. Revise `eval/results.json` manualmente: uma resposta é fiel se cada afirmação sobre a lei se apoia no texto de um dos dispositivos listados.

### Calibração do limiar

`CHATCDC_MAX_DISTANCE` (padrão 0,35) foi escolhido com base nas distâncias observadas, não em uma otimização. No conjunto atual, as distâncias do melhor resultado se sobrepõem entre perguntas dentro e fora do escopo, então o portão 1 sozinho recusa pouco; o portão 2 (relevância) é o que faz a recusa. Ajuste o limiar apenas com um conjunto de avaliação maior.

### Limitações conhecidas

- **Vocabulário:** sem um termo do glossário, perguntas muito coloquiais ainda podem não encontrar o artigo certo.
- **Versão da lei:** a ingestão usa a página compilada do Planalto no momento da execução. Não há histórico de versões.
- **Modelo pequeno:** o Gemma 3 4B nem sempre segue instruções de formato; por isso o portão de relevância é um passo separado e determinístico no código.
- **Sem jurisprudência:** o sistema usa apenas o texto do CDC, conforme o escopo.


## Dependências fixadas

`requirements.txt` fixa as versões validadas. Pontos de atenção:

- O ChromaDB 1.5.9 exige um conjunto específico de pacotes OpenTelemetry (fixados em `requirements.txt`). Versões mais novas quebram a importação com `No module named 'opentelemetry.semconv.resource'`.
- O pypugjs 7.0.0 não tem adaptador próprio para FastAPI. O projeto usa a extensão Jinja2 do pypugjs (`pypugjs.ext.jinja.PyPugJSExtension`) junto ao `Jinja2Templates` do FastAPI. Não há servidor Node.js.
- Os prefixos de embedding seguem a [documentação do EmbeddingGemma](https://ai.google.dev/gemma/docs/embeddinggemma/inference-embeddinggemma-with-sentence-transformers?hl=en): consulta `task: search result | query: {texto}`, documento `title: {título|none} | text: {texto}`. A dimensão de embedding medida no modelo instalado é 768 (`tests/test_integration.py`).

## Segurança e privacidade

- `ADMIN_TOKEN` protege a ingestão. Se estiver vazio, o endpoint de ingestão fica desabilitado.
- Os dados de conversa ficam apenas no SQLite local. Nada sai da máquina além do download do CDC.
- `.env`, `data/` e `eval/results.json` estão no `.gitignore`.
