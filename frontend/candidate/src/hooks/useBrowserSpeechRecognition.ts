"use client";

import { useEffect, useRef } from "react";

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: SpeechRecognitionResultEventLike) => void) | null;
  onend: (() => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  start(): void;
  abort(): void;
}

interface SpeechRecognitionResultEventLike {
  resultIndex: number;
  results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }>;
}

interface SpeechWindow extends Window {
  SpeechRecognition?: new () => SpeechRecognitionLike;
  webkitSpeechRecognition?: new () => SpeechRecognitionLike;
}

interface Options {
  enabled: boolean;
  language?: string;
  speaking: boolean;
  onTranscript: (text: string) => void;
  onUnavailable: () => void;
}

/** Use browser speech recognition when the agent is in text transport mode. */
export function useBrowserSpeechRecognition({
  enabled,
  language = "en-US",
  speaking,
  onTranscript,
  onUnavailable,
}: Options) {
  const speakingRef = useRef(speaking);
  speakingRef.current = speaking;

  useEffect(() => {
    if (!enabled) return;

    const speechWindow = window as SpeechWindow;
    const Recognition = speechWindow.SpeechRecognition ?? speechWindow.webkitSpeechRecognition;
    if (!Recognition) {
      onUnavailable();
      return;
    }

    const recognition = new Recognition();
    recognition.continuous = true;
    recognition.interimResults = false;
    recognition.lang = language;
    let active = true;
    const fallbackToText = () => {
      if (!active) return;
      active = false;
      recognition.abort();
      onUnavailable();
    };

    recognition.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        const browserSpeaking =
          "speechSynthesis" in window &&
          (window.speechSynthesis.speaking || window.speechSynthesis.pending);
        const text = result[0]?.transcript.trim();
        if (result.isFinal && text && !speakingRef.current && !browserSpeaking) {
          onTranscript(result[0].transcript.trim());
        }
      }
    };
    recognition.onerror = ({ error }) => {
      if (error && error !== "no-speech" && error !== "aborted") fallbackToText();
    };
    recognition.onend = () => {
      if (!active) return;
      try {
        recognition.start();
      } catch {
        fallbackToText();
      }
    };

    try {
      recognition.start();
    } catch {
      fallbackToText();
    }
    return () => {
      active = false;
      recognition.abort();
    };
  }, [enabled, language, onTranscript, onUnavailable]);
}
