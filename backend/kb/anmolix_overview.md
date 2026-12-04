# Anmolix Company Overview

Anmolix builds an in-house AI meeting assistant that joins our custom meeting interface, listens to live speakers, answers questions strictly from approved company knowledge base documents, and generates structured post-meeting notes.

# Anmolix Cloud & Voice Stack

Anmolix runs in AWS Mumbai (ap-south-1) using Amazon Bedrock with Meta Llama 3 70B Instruct for grounded Q&A and meeting summaries, Amazon Polly neural voice Kajal for Indian English and Hindi speech output, and self-hosted CPU faster-whisper with Silero VAD for speech-to-text.

# Guardrails & No-Commitments Policy

The assistant must answer exclusively from retrieved knowledge base context and never guess or invent facts. It must never commit to delivery dates, pricing, budgets, contracts, or binding decisions on the owner's behalf.

# Leadership & Roadmap

Diksha is the Founding Engineer at Anmolix leading the meeting assistant architecture. The current roadmap progresses from the local audio loop proof of concept to sub-150ms barge-in interruption, caching, and multi-participant rooms with Host and Guest controls.
