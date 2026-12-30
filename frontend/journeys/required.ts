import type { FullConfig, Reporter, Suite, TestCase, TestResult } from '@playwright/test/reporter';

export default class RequiredJourneys implements Reporter {
  private missing: string[] = [];

  onBegin(config: FullConfig, suite: Suite) {
    for (const project of config.projects) {
      const tests = suite.allTests().filter(test => test.parent.project()?.name === project.name);
      for (const tag of ['@F1', '@F2', '@F3', '@F4', '@F5', '@F6']) {
        if (!tests.some(test => test.tags.includes(tag))) this.missing.push(project.name + ' ' + tag);
      }
    }
  }

  onTestEnd(test: TestCase, result: TestResult) {
    if (result.status === 'skipped' || test.expectedStatus !== 'passed') this.missing.push(test.title);
  }

  async onEnd() {
    if (this.missing.length) {
      console.error('Missing or disabled journeys', this.missing);
      return { status: 'failed' as const };
    }
  }
}
