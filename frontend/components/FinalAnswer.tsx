// frontend/components/FinalAnswer.tsx
"use client";

import { InlineMath } from "react-katex";
import "katex/dist/katex.min.css";
import { FinalAnswer as FinalAnswerType, VerificationStatus } from "@/lib/types";

function Value({ answer }: { answer: FinalAnswerType }) {
  return answer.value_latex ? <InlineMath math={answer.value_latex} /> : <span className="font-mono">{answer.value}</span>;
}

export default function FinalAnswer({
  answers,
  fallback,
  units,
  status,
}: {
  answers: FinalAnswerType[];
  fallback: string | null;
  units: string | null;
  status: VerificationStatus | null;
}) {
  // Only a real, matching claim earns "cross-checked"; anything else says what actually happened.
  const heading =
    status === "cross_checked"
      ? "Computed & cross-checked answer"
      : status === "computed_unchecked"
        ? "Computed answer (not cross-checked)"
        : "Computed answer";

  return (
    <div className="bg-[#2A2010] border border-[#BA7517] rounded-lg px-4 py-3 mt-1">
      <div className="flex items-center gap-2 text-sm text-[#EF9F27] mb-1">
        <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
          <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
        </svg>
        {heading}
      </div>
      {answers.length > 0 ? (
        <div className="flex flex-col gap-0.5 font-serif text-[#FAC775] text-lg">
          {answers.map((a) => (
            <div key={a.label}>
              {answers.length > 1 && <span className="text-[#BA7517] mr-2">{a.label} =</span>}
              <Value answer={a} /> {a.units}
            </div>
          ))}
        </div>
      ) : (
        <div className="font-serif text-[#FAC775] text-lg">
          {fallback} {units}
        </div>
      )}
    </div>
  );
}
