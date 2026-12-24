// What each provider may do with the text it receives, in one line, with the page it comes from
// (D514). Shown where a key is added or a sign-in happens; docs/models-and-cost.md holds the same
// facts in a table. Each was read on the date below: check the pages again before changing a line,
// and move the date in both places.

export const TERMS_CHECKED = 'December 24, 2026'

export interface ProviderTerms { text: string; link: string; url: string }

export const PROVIDER_TERMS: Record<string, ProviderTerms> = {
  subscription: {
    text: 'On a Pro or Max plan, Anthropic trains its models on what you send, and keeps it for five years, if your Claude account’s privacy setting allows it. With the setting off, it keeps it for 30 days.',
    link: 'Check your setting',
    url: 'https://claude.ai/settings/data-privacy-controls'
  },
  anthropic: {
    text: 'Anthropic does not train its models on what you send with a key, unless you sign up to share it. It normally keeps it for 30 days.',
    link: 'Anthropic’s terms',
    url: 'https://code.claude.com/docs/en/data-usage'
  },
  openai: {
    text: 'OpenAI does not train its models on what you send with a key, unless you choose to share it. It normally keeps it for up to 30 days, to check for abuse.',
    link: 'OpenAI’s terms',
    url: 'https://developers.openai.com/api/docs/guides/your-data'
  },
  gemini: {
    text: 'Use a key from a Google project with billing turned on. Without billing, Google uses what you send to improve its products, people may read it, and Google says not to send anything sensitive or personal.',
    link: 'Google’s terms',
    url: 'https://ai.google.dev/gemini-api/terms'
  },
  deepseek: {
    text: 'DeepSeek’s privacy policy says it stores what it collects in China and can train its models on what you send, unless you ask it not to. It does not say clearly how that applies to a key.',
    link: 'DeepSeek’s policy',
    url: 'https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html'
  },
  openrouter: {
    text: 'OpenRouter passes what you send to another company, whose own rules apply. In your OpenRouter account you can refuse companies that train on it.',
    link: 'OpenRouter’s terms',
    url: 'https://openrouter.ai/docs/guides/privacy/provider-logging'
  }
}
