/** Tiny shared store so the mock API and the mock agent agree on an interview's status. */

export interface MockInterviewEntry {
  consented: boolean;
  status: "not_started" | "in_progress" | "closed";
}

class MockRegistry {
  private entries = new Map<string, MockInterviewEntry>();

  ensure(interviewId: string): MockInterviewEntry {
    let entry = this.entries.get(interviewId);
    if (!entry) {
      entry = { consented: false, status: "not_started" };
      this.entries.set(interviewId, entry);
    }
    return entry;
  }
}

export const mockRegistry = new MockRegistry();
