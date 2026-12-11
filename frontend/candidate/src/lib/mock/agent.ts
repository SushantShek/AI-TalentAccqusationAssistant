/**
 * Scripted stand-in for the voice agent. Emits protocol messages exactly as the real agent
 * would (docs/PROTOCOL.md) and reacts to candidate messages. No LiveKit involved.
 */

import type {
  AgentMessage,
  CandidateMessage,
  IdCapturePhase,
  RoomPhase,
  UnstampedAgentMessage,
} from "../protocol";
import { sinceJoinedMs } from "../clock";
import { mockRegistry } from "./registry";

type MessageListener = (message: AgentMessage) => void;
type SpeakingListener = (speaking: boolean) => void;

const WORD_MS = 240;
const NUDGE_AFTER_MS = 14_000;
const AUTO_ANSWER_AFTER_MS = 45_000;

export class MockAgent {
  private messageListeners = new Set<MessageListener>();
  private speakingListeners = new Set<SpeakingListener>();
  private timers = new Set<ReturnType<typeof setTimeout>>();
  private phase: RoomPhase = "lobby";
  private questionIndex = -1;
  private currentPrompt: string | null = null;
  private awaitingAnswer = false;
  private paused = false;
  private stopped = false;
  private segmentCounter = 0;
  private nudgeTimer: ReturnType<typeof setTimeout> | null = null;
  private autoAdvanceTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly interviewId: string,
    private readonly firstName: string,
  ) {}

  onMessage(listener: MessageListener): () => void {
    this.messageListeners.add(listener);
    return () => this.messageListeners.delete(listener);
  }

  onSpeaking(listener: SpeakingListener): () => void {
    this.speakingListeners.add(listener);
    return () => this.speakingListeners.delete(listener);
  }

  start(): void {
    mockRegistry.ensure(this.interviewId).status = "in_progress";
    this.emit({ type: "audio_mode", mode: "browser" });
    this.after(400, () => this.setPhase("lobby"));
    this.after(1400, () => this.runIdCheck());
  }

  stop(): void {
    this.stopped = true;
    for (const timer of this.timers) clearTimeout(timer);
    this.timers.clear();
    this.clearAnswerTimers();
  }

  /** Candidate -> agent. */
  receive(message: CandidateMessage): void {
    if (this.stopped) return;
    switch (message.type) {
      case "candidate_text":
        this.emit({
          type: "caption",
          speaker: "candidate",
          text: message.text,
          final: true,
          segment_id: this.nextSegment("c"),
        });
        this.handleAnswer();
        break;
      case "request_repeat":
        if (this.currentPrompt) {
          this.clearAnswerTimers();
          void this.speak(`Of course. ${this.currentPrompt}`).then(() => this.armAnswerTimers());
        }
        break;
      case "request_pause":
        this.paused = true;
        this.clearAnswerTimers();
        void this.speak("Of course, take your time. Let me know when you are ready to continue.");
        break;
      case "request_stop":
        this.clearAnswerTimers();
        void this.closeInterview(true);
        break;
      case "device":
        console.debug("[mock] device update", message);
        break;
      case "id_frame":
        console.debug(`[mock] received ${message.kind} frame (${message.frame_b64.length} chars)`);
        break;
    }
  }

  // ---- script --------------------------------------------------------------------------

  private async runIdCheck(): Promise<void> {
    this.setPhase("id_check");
    const say = (phase: IdCapturePhase, hint: string) => this.emit({ type: "id_capture", phase, hint });

    say("start", "Please hold your photo ID up to the camera, inside the frame.");
    await this.speak("To begin, please hold your photo ID up to the camera, inside the frame.");
    await this.wait(2200);
    say("hold_still", "Hold still for a moment.");
    await this.wait(1600);
    say("captured", "Thank you.");
    await this.wait(1400);
    say("start", "Now please lower the ID and look straight at the camera.");
    await this.speak("Thank you. Now please lower the ID and look straight at the camera.");
    await this.wait(1800);
    say("hold_still", "Hold still.");
    await this.wait(1500);
    say("captured", "Got it.");
    await this.wait(1000);
    say("done", "That is done, thank you.");
    await this.wait(600);
    await this.runIntro();
  }

  private async runIntro(): Promise<void> {
    this.setPhase("intro");
    this.currentPrompt = `Hi ${this.firstName}, I am Ada, an AI interviewer. This conversation is recorded and a member of the hiring team will review it afterwards. We have about thirty minutes. Are you ready to begin?`;
    await this.speak(this.currentPrompt);
    this.awaitAnswer();
  }

  private readonly questions = [
    "Could you tell me about a recent project you worked on, and what your role in it was?",
    "Thinking about that project, what was the hardest technical decision you had to make, and how did you approach it?",
    "If you had to start the same project again, what would you do differently?",
  ];

  private async nextQuestion(): Promise<void> {
    this.questionIndex += 1;
    if (this.questionIndex >= this.questions.length) {
      await this.closeInterview(false);
      return;
    }
    if (this.phase !== "questioning") this.setPhase("questioning");

    // Exercise the text fallback once, on the second question.
    if (this.questionIndex === 1) {
      this.emit({ type: "fallback", mode: "text" });
      await this.speak("I am having trouble hearing you clearly. For the next question, please type your answer.");
    } else if (this.questionIndex === 2) {
      this.emit({ type: "fallback", mode: "voice" });
    }

    const ack = this.questionIndex === 0 ? "Thank you. " : "Thank you, that is clear. ";
    this.currentPrompt = this.questions[this.questionIndex];
    await this.speak(ack + this.currentPrompt);
    this.awaitAnswer();
  }

  private async closeInterview(byCandidate: boolean): Promise<void> {
    if (this.phase === "closing" || this.phase === "ended") return;
    this.awaitingAnswer = false;
    this.setPhase("closing");
    this.currentPrompt = null;
    const text = byCandidate
      ? `Of course, we can stop here. Thank you for your time today, ${this.firstName}. The team will be in touch with the next steps.`
      : `Thank you, ${this.firstName}, that is everything from me. The team will be in touch within five working days with the next steps. It was good to talk with you. Goodbye.`;
    await this.speak(text);
    this.emit({
      type: "closing",
      message: `Thank you for your time today, ${this.firstName}. The team will be in touch within five working days with the next steps.`,
    });
    await this.wait(2500);
    this.setPhase("ended");
    mockRegistry.ensure(this.interviewId).status = "closed";
  }

  // ---- helpers -------------------------------------------------------------------------

  private awaitAnswer(): void {
    this.awaitingAnswer = true;
    this.paused = false;
    this.armAnswerTimers();
  }

  private handleAnswer(): void {
    if (!this.awaitingAnswer && !this.paused) return;
    this.awaitingAnswer = false;
    this.paused = false;
    this.clearAnswerTimers();
    this.after(900, () => void this.nextQuestion());
  }

  private armAnswerTimers(): void {
    this.clearAnswerTimers();
    if (this.paused) return;
    this.nudgeTimer = setTimeout(() => {
      if (this.awaitingAnswer && !this.paused) {
        this.emit({ type: "nudge", text: "Take your time. Would it help if I rephrased the question?" });
      }
    }, NUDGE_AFTER_MS);
    this.autoAdvanceTimer = setTimeout(() => {
      if (this.awaitingAnswer && !this.paused) this.handleAnswer();
    }, AUTO_ANSWER_AFTER_MS);
  }

  private clearAnswerTimers(): void {
    if (this.nudgeTimer) clearTimeout(this.nudgeTimer);
    if (this.autoAdvanceTimer) clearTimeout(this.autoAdvanceTimer);
    this.nudgeTimer = null;
    this.autoAdvanceTimer = null;
  }

  private setPhase(phase: RoomPhase): void {
    this.phase = phase;
    this.emit({ type: "state", state: phase });
  }

  /** Emits agent_text up front, then streams captions word by word, like TTS + STT would. */
  private async speak(text: string): Promise<void> {
    if (this.stopped) return;
    this.emit({ type: "agent_text", text });
    this.setSpeaking(true);
    const segmentId = this.nextSegment("a");
    const words = text.split(" ");
    let spoken = "";
    for (let i = 0; i < words.length; i += 1) {
      if (this.stopped) return;
      spoken = spoken ? `${spoken} ${words[i]}` : words[i];
      const final = i === words.length - 1;
      this.emit({ type: "caption", speaker: "agent", text: spoken, final, segment_id: segmentId });
      await this.wait(final ? 300 : WORD_MS);
    }
    this.setSpeaking(false);
  }

  private setSpeaking(speaking: boolean): void {
    for (const listener of this.speakingListeners) listener(speaking);
  }

  private emit(message: UnstampedAgentMessage): void {
    if (this.stopped) return;
    const stamped = { ...message, at_ms: sinceJoinedMs() } as AgentMessage;
    for (const listener of this.messageListeners) listener(stamped);
  }

  private nextSegment(prefix: string): string {
    this.segmentCounter += 1;
    return `${prefix}-${this.segmentCounter}`;
  }

  private after(ms: number, fn: () => void): void {
    const timer = setTimeout(() => {
      this.timers.delete(timer);
      if (!this.stopped) fn();
    }, ms);
    this.timers.add(timer);
  }

  private wait(ms: number): Promise<void> {
    return new Promise((resolve) => this.after(ms, resolve));
  }
}
