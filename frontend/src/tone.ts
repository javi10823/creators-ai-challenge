export type Tone = 'neutral' | 'warn' | 'good' | 'bad' | 'info'

/** The colour a conversation status gets everywhere in the UI. */
export const toneOf = (status: string): Tone =>
  status === 'closed'
    ? 'good'
    : status === 'declined' || status === 'spam' || status === 'lost'
      ? 'bad'
      : status === 'awaiting_creator'
        ? 'warn'
        : status === 'awaiting_brand'
          ? 'info'
          : 'neutral'
