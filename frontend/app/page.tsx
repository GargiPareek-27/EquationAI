// frontend/app/page.tsx
"use client";

import { useState } from "react";
import ProblemInput from "@/components/ProblemInput";
import StepRenderer from "@/components/StepRenderer";
import FinalAnswer from "@/components/FinalAnswer";
import ClarificationNeeded from "@/components/ClarificationNeeded";
import { solveProblem, SolveError } from "@/lib/api-client";
import { SolutionPlan } from "@/lib/types";

export default function Home() {
  const [plan, setPlan] = useState<SolutionPlan | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isNetworkError, setIsNetworkError] = useState(false);

  async function handleSubmit(problemText: string) {
    setLoading(true);
    setError(null);
    setIsNetworkError(false);
    setPlan(null);
    try {
      const result = await solveProblem(problemText);
      setPlan(result);
    } catch (e) {
      if (e instanceof SolveError) {
        setError(e.message);
        setIsNetworkError(e.isNetworkError);
      } else {
        setError("Something unexpected went wrong.");
      }
    } finally {
      setLoading(false);
    }
  }

  const lastResult = plan?.steps[plan.steps.length - 1]?.result ?? null;

  return (
    <main className="flex flex-col items-center min-h-screen px-6 py-16 gap-8">
      <div className="text-center mb-2">
        <h1 className="font-serif text-4xl text-[#F5F0E4] tracking-tight">EquationAI</h1>
        <p className="text-[#8B96A8] text-sm mt-2">Step-by-step math, computed by SymPy and cross-checked</p>
      </div>

      <ProblemInput onSubmit={handleSubmit} loading={loading} />

      {error && (
        <div className="w-full max-w-2xl p-4 bg-[#2A1414] border border-[#8B3A3A] rounded-lg">
          <div className="font-medium text-[#E88] mb-1">
            {isNetworkError ? "Connection problem" : "Something went wrong"}
          </div>
          <div className="text-[#D99] text-sm">{error}</div>
        </div>
      )}

      {plan && !plan.is_solvable && <ClarificationNeeded message={plan.clarification_needed} />}

      {plan && plan.is_solvable && (
        <div className="w-full max-w-2xl flex flex-col gap-3">
          {plan.verification_warning && (
            <div className="p-4 bg-[#2A2515] border border-[#6B5A2E] rounded-lg">
              <div className="font-medium text-[#D4A84E] mb-1">Lower-confidence result</div>
              <div className="text-[#B8AC8E] text-sm">
                The steps below were computed successfully, but the AI&apos;s own independent
                sanity-check produced a different answer than the computation. Double-check
                this result before relying on it.
              </div>
            </div>
          )}

          {plan.verification_status === "computed_unchecked" && (
            <div className="px-4 py-2 bg-[#16233A] border border-[#2A3A54] rounded-lg text-xs text-[#8B96A8]">
              Every step was computed by SymPy, but no independent answer was available to compare against,
              so this result is not cross-checked.
            </div>
          )}

          {plan.repair_attempts > 0 && !plan.verification_warning && (
            <div className="px-4 py-2 bg-[#16233A] border border-[#2A3A54] rounded-lg text-xs text-[#8B96A8]">
              The first attempt hit an error while computing, so the plan was automatically corrected
              ({plan.repair_attempts} {plan.repair_attempts === 1 ? "retry" : "retries"}).
            </div>
          )}

          {plan.steps.map((step) => (
            <StepRenderer key={step.step_id} step={step} />
          ))}

          {(plan.final_answers.length > 0 || plan.final_answer_variable) && (
            <FinalAnswer
              answers={plan.final_answers}
              fallback={lastResult}
              units={plan.final_answer_units}
              status={plan.verification_status}
            />
          )}
        </div>
      )}
    </main>
  );
}
