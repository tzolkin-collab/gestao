// O que mais de um módulo do chat usa. Sem DOM: roda também nos testes de Node.

export const AGENT_NAMES = { claude: "Claude Code", antigravity: "Antigravity" };

// 1234 -> "1,2 mil"
export const thousands = (n) => (n >= 1e6 ? `${(n / 1e6).toLocaleString("pt-BR", { maximumFractionDigits: 2 })} mi` : n >= 1000 ? `${(n / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil` : String(n));
