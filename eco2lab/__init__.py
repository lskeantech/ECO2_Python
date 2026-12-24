"""eco2lab — VS Code 대화용 연구 입력 도구(표준 라이브러리 전용).

에이전트(Claude/Codex)가 사용자의 말을 해석해 lab 입력 JSON을 만들면, 이 패키지는
결정론적으로 검증(preflight)·실험계획 전개·일괄 실행·결과 정리만 한다.
에너지 계산은 하지 않고 기존 순수 Python 엔진(eco2py, CLI run 경로)에 위임한다.
"""
__version__ = "lab-1.0"


class LabError(Exception):
    """입력 거부(누락·오류 목록 포함)."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))
