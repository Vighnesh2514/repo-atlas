import type { Page } from "@playwright/test";

/**
 * Collect rendered text plus common value/attribute surfaces that can leak a
 * secret without appearing in `innerText`. This is intentionally explicit
 * about its scope: it is not a complete DOM serialization.
 */
export async function collectRenderedValues(page: Page): Promise<string> {
  return page.evaluate(() => {
    const values: string[] = [document.body.innerText];
    const attributeNames = ["title", "aria-label", "placeholder", "value"];

    for (const element of Array.from(
      document.querySelectorAll(
        "[title], [aria-label], [placeholder], input, textarea, select",
      ),
    )) {
      for (const attributeName of attributeNames) {
        const attributeValue = element.getAttribute(attributeName);
        if (attributeValue) {
          values.push(attributeValue);
        }
      }
      if (
        element instanceof HTMLInputElement ||
        element instanceof HTMLTextAreaElement ||
        element instanceof HTMLSelectElement
      ) {
        values.push(element.value);
      }
    }

    return values.join("\n");
  });
}
