import assert from "node:assert/strict";
import test from "node:test";
import { integrityCues } from "../lib/integrity-cues";

const kinds = (abstract: string, title = "CT segmentation") =>
  integrityCues(title, abstract).map((cue) => cue.kind);

test("publication notices are records in their own right, including ordinary corrections", () => {
  for (const title of [
    'Retraction notice to "Models for MRI"',
    "Retraction Note: Models for MRI",
    "Publisher Correction: Models for MRI",
    'Corrections to "Models for MRI"',
    "Correction to: Models for MRI",
    "Erratum: Models for MRI",
    "Corrigendum to ‘Models for MRI’",
    "Expression of concern: Models for MRI",
    "勘误：医学图像分割",
  ]) {
    const [cue] = integrityCues(title, "We obtained accuracy of 120%.");
    assert.deepEqual(kinds("", title), ["notice"], title);
    assert.equal(cue.excerpt, title);
    assert.match(cue.en, /publication notice/);
  }
});

test("explicit status text is distinct from an editorial notice", () => {
  for (const title of [
    "RETRACTED: Model",
    "[Withdrawn] Model",
    "Withdrawn as duplicate: Model",
    "已撤稿：模型",
  ])
    assert.match(integrityCues(title, "")[0].en, /withdrawal/);
  assert.deepEqual(kinds("This preprint has been withdrawn by its authors."), ["notice"]);
  assert.deepEqual(kinds("本文已被撤回。"), ["notice"]);
  assert.deepEqual(kinds("We studied retracted papers.", "Retraction of anterior teeth on CT"), []);
  assert.deepEqual(kinds("Two patients were withdrawn.", "Correction for motion in cardiac MRI"), []);
  assert.deepEqual(kinds("This paper has not been withdrawn."), []);
  assert.deepEqual(kinds(""), []);
});

test("out-of-range percentages and negative scores trigger a unit check, never a fraud verdict", () => {
  for (const text of ["The Dice score was 120%.", "Sensitivity of −4%.", "AUC = -0.13.", "准确率为101％。"])
    assert.deepEqual(kinds(text), ["metric"], text);
  for (const text of [
    "The sensitivity was 100% and DSC 99.9.",
    "AUC 1.0, specificity 0%, Dice of 95.5.",
    "The gain in accuracy was 110%.",
    "The relative accuracy was 105%.",
    "We did not report accuracy of 150%.",
    "AUC = 142 ± 25 mg h/L.",
    "A change in balanced accuracy −0.015 to +0.029.",
    "The estimate was $Δ$AUROC -0.0063.",
    "The mean Dice score was 1.19 percentage points higher.",
    "Dorr accuracy was 130/140 (92.86%).",
    "AUC = 110e-3.",
    "The specificity of 124I-evuzamitide PET was measured.",
    "At a resolution of 1.8 mm, accuracy = 387 ± 110 µε.",
    "Performance improved by 120%, P = 9.72 x 10^-76.",
  ])
    assert.deepEqual(kinds(text), [], text);
});

test("only adjacent confidence intervals of the same scale are compared, allowing rounding", () => {
  for (const text of [
    "Sensitivity of 79.2% (95% CI, 76.0-82.4) and specificity of 98.4% (95% CI, 76.0-82.4).",
    "AUROC 0.85 (95% confidence interval 0.92 to 0.97).",
    "Accuracy was 80% [95% CI: 85%–72%].",
    "特异度为92.6%（95%置信区间：84.3%至90.0%）。",
  ]) {
    const cues = integrityCues("", text);
    assert.deepEqual(
      cues.map((cue) => cue.kind),
      ["consistency"],
      text,
    );
    assert.equal(cues[0].excerpt, text);
  }
  for (const text of [
    "AUC 0.92 (95% CI, 91.1-92.9%).",
    "Accuracy was 75.5% (95% CI 0.702–0.80).",
    "The F1 score was 0.9 (95% CI 0.91-0.95).",
    "Sensitivity 98.4%, mean error 78 (95% CI 76.0-82.4).",
    "AUC 0.81 and accuracy of 95% (95% CI 94%-96%).",
    "The change in Dice was 0.02 (95% CI 0.10-0.20).",
    "The reported 95% CI was 0.8 to 0.7.",
  ])
    assert.deepEqual(kinds(text), [], text);
});

test("image and slice splits raise a patient-independence question", () => {
  for (const text of [
    "US images were randomly split into training and validation cohorts at a 7:3 ratio.",
    "We used an image-level training-validation split; no independent test set was used.",
    "We randomly assigned slices to the training and test sets.",
    "Scans from the same patient appeared in both training and test sets.",
    "按切片随机划分训练集和测试集。",
    "同一患者的图像同时出现在训练集和验证集。",
  ])
    assert.deepEqual(kinds(text), ["split"], text);
});

test("split evidence preserves an explicit limitation disclosed later in the abstract", () => {
  const split = "We used an image-level split for training and testing.";
  const limit = "This split does not ensure patient-independent evaluation.";
  const [cue] = integrityCues("MRI", split + " Accuracy was 85%. " + limit);
  assert.equal(cue.excerpt, split + " … " + limit);
  assert.match(cue.zh, /披露/);
});

test("guarded splits, protocol comparisons, background examples and negation are skipped", () => {
  for (const text of [
    "We compared random slice-level splitting of train and test sets and case-disjoint splitting.",
    "Its image-level train-test split is patient-leaky. Scores dropped on the patient-wise split.",
    "Images were randomly assigned to training and test sets. There was no patient overlap.",
    "Images were randomly assigned to training and test sets with one image per patient.",
    "Images were randomly assigned to training and test sets. The data were grouped by patient.",
    "The MRI slices were randomly split to training and testing at the patient level.",
    "Images were randomly assigned to training and test sets with no overlap between patients.",
    "We randomly split images into training and test sets using stratification by patient.",
    "Images were randomly assigned to training and test sets on a per-patient basis.",
    "We used a patient-level split rather than an image-level train-test split.",
    "We did not use an image-level train-test split.",
    "Earlier studies could have used an image-level training-validation split.",
    "No images from the same patient appeared in both training and test sets.",
    "We performed slice-level segmentation and used patients for training and testing.",
    "未按图像随机划分训练集和测试集。",
  ])
    assert.deepEqual(kinds(text), [], text);
});

test("return one bilingual excerpt per category in reading order", () => {
  const text = "We randomly split images into training and test sets. Accuracy 105%. Accuracy 110%.";
  const cues = integrityCues("", text);
  assert.deepEqual(
    cues.map((c) => c.kind),
    ["split", "metric"],
  );
  assert.equal(cues[1].excerpt, "Accuracy 105%.");
  for (const cue of cues) assert.ok(cue.zh && cue.en && cue.excerpt);
  assert.deepEqual(integrityCues("", text), cues);
});
