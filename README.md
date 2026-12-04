# ChatCDC

Assistente de perguntas sobre o Código de Defesa do Consumidor (Lei nº 8.078/1990).
Monólito FastAPI com interface Pug (renderizada via pypugjs), SQLite, ChromaDB e modelos locais no Ollama.
Nenhuma API externa de IA é usada.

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
| POST | `/chat` | Envia uma pergunta (`session_id` opcional) |
| GET | `/history/{session_id}` | Histórico de uma sessão |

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
.venv/bin/python -m eval.run_eval --generate   # também gera respostas (≈ 6 min em CPU)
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

- **Granularidade:** artigos longos (por exemplo, o art. 39, com vários incisos) geram um vetor diluído. No conjunto atual, Art. 39 e Art. 43 não aparecem entre os 4 primeiros para as perguntas que os têm como fundamento. O próximo passo natural é indexar incisos e parágrafos longos como unidades separadas, mantendo o artigo como metadado.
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
