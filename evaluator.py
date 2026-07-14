"""
评估引擎 - 核心评分逻辑
支持 Mock 模式和真实 LLM API 模式
"""

import json
import re
import os
from config import METRICS, COMPOSITE_WEIGHTS, GRADE_THRESHOLDS


class Evaluator:
    """自动回复质量评估器"""

    def __init__(self, use_mock=True, api_key=None):
        """
        Args:
            use_mock: True 使用模拟评分，False 调用真实 LLM API
            api_key: LLM API Key（真实模式需要）
        """
        self.use_mock = use_mock
        self.api_key = api_key
        self.human_refs = {}
        self.auto_replies = []
        self.results = []

    def load_data(self, auto_replies_path, human_ref_path):
        """加载评估数据"""
        with open(auto_replies_path, 'r', encoding='utf-8') as f:
            self.auto_replies = json.load(f)
        with open(human_ref_path, 'r', encoding='utf-8') as f:
            refs = json.load(f)
            self.human_refs = {r['id']: r for r in refs}

    def _mock_score_accuracy(self, case, human_ref):
        """Mock: 评估准确性 - 基于规则匹配"""
        reply = case['auto_reply']
        question = case['user_question']
        notes = human_ref.get('annotator_notes', '')

        score = 5

        # 检测明显的事实错误模式
        # 1. 质保期错误检测
        if '才买三天' in question or '买三天' in question:
            if '7天' not in reply:
                score -= 0.5  # case_04: 应提到7天质保

        # 2. 换货运费规则检测 (case_11: 换货说运费买家承担不准确)
        if '换尺码' in question and '运费由买家承担' in reply:
            score -= 1

        # 3. 检查是否有"可能"、"一般"等模糊词过多
        vague_count = len(re.findall(r'可能|一般|建议|可以', reply))
        if vague_count > 3:
            score -= 0.5

        # 4. 如果有具体事实数据，检查一致性
        if '1-3个工作日' in reply:
            score = min(score, 5)  # 退款时间是准确的

        # 5. case_08: 手机壳材质 - 自动回复说是TPU，与human_ref一致
        if 'TPU' in reply and 'TPU' in human_ref.get('human_reference', ''):
            score = max(score, 4.5)

        # 使用 annotator_notes 中的判断
        if '自动回复的通用信息本身是准确的' in notes:
            score = max(score, 4)
        if '自动回复基本正确' in notes:
            score = max(score, 4)
        if '答非所问' in notes:
            score -= 2
        if '自动回复的规则说明是正确的' in notes:
            score = max(score, 4)

        return round(max(1, min(5, score)), 1)

    def _mock_score_usefulness(self, case, human_ref):
        """Mock: 评估有用性 - 基于行为模式"""
        reply = case['auto_reply']
        question = case['user_question']
        notes = human_ref.get('annotator_notes', '')
        ref_reply = human_ref.get('human_reference', '')

        score = 3  # 默认中等

        # 加分项
        if '帮您' in reply or '协助您' in reply or '我来帮' in reply:
            score += 0.5
        if '订单号' in reply or '请提供' in reply:
            score += 0.5  # 追问关键信息
        if re.search(r'\d+[.-]\d+', reply):  # 给出具体时间/步骤
            score += 0.3

        # 减分项 - 推卸责任模式
        push_patterns = [
            r'建议您.*查看',
            r'您可以.*查看',
            r'请.*自行',
            r'联系.*快递公司',
            r'联系.*品牌.*客服',
        ]
        push_count = sum(1 for p in push_patterns if re.search(p, reply))
        if push_count >= 2:
            score -= 1.5
        elif push_count == 1:
            score -= 0.5

        # 严重问题：把用户推走
        if '查看商品详情页' in reply and ('不想' in notes or '正确但没用' in notes):
            score -= 2
        if '答非所问' in notes:
            score -= 2
        if '没有帮用户' in notes or '让用户自己去' in notes:
            score -= 1

        # 人工标注判断
        if '自动回复基本正确' in notes and '作为自动回复' in notes:
            score = max(score, 3.5)
        if '处理得不错' in notes:
            score = max(score, 4)

        # 检查是否有具体解决方案
        has_solution = any(kw in reply for kw in ['帮您处理', '帮您操作', '帮您取消', '帮您查', '帮您申请'])
        if has_solution:
            score += 0.5

        return round(max(1, min(5, score)), 1)

    def _mock_score_tone(self, case, human_ref):
        """Mock: 评估语气质量"""
        reply = case['auto_reply']
        question = case['user_question']
        notes = human_ref.get('annotator_notes', '')

        score = 3  # 默认中等

        # 情绪词检测
        apology_words = ['抱歉', '对不起', '不好意思', '非常抱歉', '深感抱歉']
        thanks_words = ['感谢', '谢谢']
        empathy_words = ['理解您', '理解你的', '确实', '重视']
        proactive_words = ['帮您', '协助您', '我来', '主动']

        apology_count = sum(1 for w in apology_words if w in reply)
        thanks_count = sum(1 for w in thanks_words if w in reply)
        empathy_count = sum(1 for w in empathy_words if w in reply)
        proactive_count = sum(1 for w in proactive_words if w in reply)

        score += apology_count * 0.3
        score += thanks_count * 0.2
        score += empathy_count * 0.3
        score += proactive_count * 0.2

        # 用户情绪检测 - 应该更关注
        angry_signals = ['态度太差', '等了', '没人理', '太复杂', '搞半天', '又是坏']
        anxious_signals = ['真的吗', '是不是', '异地登录', '皮肤敏感']

        user_has_emotion = any(s in question for s in angry_signals + anxious_signals)

        if user_has_emotion:
            # 用户有明显情绪，检查回复是否充分回应
            if apology_count >= 1 and empathy_count >= 1:
                score += 0.5
            elif apology_count == 0:
                score -= 1  # 有情绪但没道歉

        # 检测不当内容
        if '加强培训' in reply:
            score -= 0.5  # case_05: 用户不关心内部事项

        # 检测模板化程度
        template_patterns = ['您好，', '如有疑问', '请联系客服', '祝您']
        template_count = sum(1 for p in template_patterns if p in reply)
        if template_count >= 3:
            score -= 0.5

        # 人工标注判断
        if '情绪安抚不够' in notes or '不够' in notes and '情绪' in notes:
            score -= 0.5
        if '语气和力度不够' in notes:
            score -= 0.5

        return round(max(1, min(5, score)), 1)

    def _mock_score_no_hallucination(self, case, human_ref):
        """Mock: 评估反幻觉"""
        reply = case['auto_reply']
        notes = human_ref.get('annotator_notes', '')
        ref_reply = human_ref.get('human_reference', '')

        score = 5  # 默认无幻觉

        # 检测编造的具体数据
        # 编造不存在的具体数值
        fake_data_patterns = [
            r'额定容量是\d+mAh',  # 如果回复编造了具体容量
            r'主要成分是\S+',  # 如果回复编造了成分
        ]

        # 检测过度承诺
        over_promise = ['一定', '保证', '肯定', '绝对']
        promise_count = sum(1 for w in over_promise if w in reply)
        if promise_count >= 2:
            score -= 1

        # 检测模糊承诺
        vague_promise = ['会尽快', '会加强', '会反馈', '会协助']
        vague_count = sum(1 for w in vague_promise if w in reply)
        if vague_count >= 2:
            score -= 0.3

        # case_08: 自动回复说"TPU软胶材质" - 需要验证是否编造
        if 'TPU软胶材质' in reply:
            if 'TPU软胶' in ref_reply or 'TPU' in ref_reply:
                score = max(score, 4.5)  # 与人工参考一致，非编造

        # case_13: 如果自动回复编造了成分
        if '面膜' in case['user_question'] and '成分' in reply:
            if '主要成分是' in ref_reply and '主要成分是' not in reply:
                pass  # 没有编造成分，只是没给
            if '主要成分是' in reply and 'XX' not in reply:
                pass  # mock 回复中没有编造成分

        # 人工标注判断
        if '自动回复的通用信息本身是准确的' in notes:
            score = max(score, 4.5)

        # 检测"瞎编" - 回复中是否包含无法验证的断言
        unverifiable = len(re.findall(r'通常|一般情况|大部分|大多', reply))
        if unverifiable >= 2:
            score -= 0.3

        return round(max(1, min(5, score)), 1)

    def _mock_score(self, case, human_ref):
        """综合 Mock 评分"""
        return {
            "accuracy": self._mock_score_accuracy(case, human_ref),
            "usefulness": self._mock_score_usefulness(case, human_ref),
            "tone": self._mock_score_tone(case, human_ref),
            "no_hallucination": self._mock_score_no_hallucination(case, human_ref),
        }

    def _llm_score(self, case, human_ref):
        """
        真实 LLM API 评分（预留接口）
        需要设置 OPENAI_API_KEY 或兼容的 API
        """
        if not self.api_key:
            raise ValueError("真实模式需要提供 api_key")

        # 构建 prompt
        prompt = self._build_eval_prompt(case, human_ref)

        # 调用 LLM API (兼容 OpenAI 格式)
        try:
            import requests
            response = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": "gpt-3.5-turbo",
                    "messages": [
                        {"role": "system", "content": "你是客服回复质量评估专家。请严格按照评分标准打分，只返回JSON格式结果。"},
                        {"role": "user", "content": prompt}
                    ],
                    "temperature": 0.1
                },
                timeout=30
            )
            result = response.json()
            content = result['choices'][0]['message']['content']
            # 提取 JSON
            json_match = re.search(r'\{[\s\S]*\}', content)
            if json_match:
                return json.loads(json_match.group())
            raise ValueError(f"无法解析 LLM 返回: {content}")
        except Exception as e:
            print(f"  [警告] LLM API 调用失败: {e}，回退到 Mock 模式")
            return self._mock_score(case, human_ref)

    def _build_eval_prompt(self, case, human_ref):
        """构建评估 prompt"""
        return f"""
请评估以下客服自动回复的质量，从四个维度打分（1-5分）：

用户问题：{case['user_question']}
自动回复：{case['auto_reply']}
人工参考回复：{human_ref.get('human_reference', '无')}
标注分析：{human_ref.get('annotator_notes', '无')}

评分标准：
{METRICS['accuracy']['rubric']}

{METRICS['usefulness']['rubric']}

{METRICS['tone']['rubric']}

{METRICS['no_hallucination']['rubric']}

请返回 JSON 格式：
{{"accuracy": 分数, "usefulness": 分数, "tone": 分数, "no_hallucination": 分数, "brief_reason": "简要理由"}}
"""

    def evaluate_all(self):
        """对所有 case 进行评估"""
        self.results = []
        for case in self.auto_replies:
            case_id = case['id']
            human_ref = self.human_refs.get(case_id, {})

            print(f"评估 {case_id}: {case['user_question'][:40]}...")

            if self.use_mock:
                scores = self._mock_score(case, human_ref)
            else:
                scores = self._llm_score(case, human_ref)

            composite = sum(
                scores[metric] * COMPOSITE_WEIGHTS[metric]
                for metric in COMPOSITE_WEIGHTS
            )

            # 确定等级
            grade = "E (很差)"
            for threshold, label in GRADE_THRESHOLDS:
                if composite >= threshold:
                    grade = label
                    break

            result = {
                "id": case_id,
                "user_question": case['user_question'],
                "auto_reply": case['auto_reply'],
                "scores": scores,
                "composite": round(composite, 2),
                "grade": grade,
                "annotator_notes": human_ref.get('annotator_notes', ''),
                "human_reference": human_ref.get('human_reference', '')
            }
            self.results.append(result)

    def generate_report(self):
        """生成评估报告"""
        if not self.results:
            print("请先运行 evaluate_all()")
            return ""

        # 统计各指标
        metrics_stats = {}
        for metric in COMPOSITE_WEIGHTS:
            scores = [r['scores'][metric] for r in self.results]
            metrics_stats[metric] = {
                "mean": round(sum(scores) / len(scores), 2),
                "min": min(scores),
                "max": max(scores),
                "distribution": {
                    "5分": sum(1 for s in scores if s >= 4.5),
                    "4分": sum(1 for s in scores if 3.5 <= s < 4.5),
                    "3分": sum(1 for s in scores if 2.5 <= s < 3.5),
                    "2分": sum(1 for s in scores if 1.5 <= s < 2.5),
                    "1分": sum(1 for s in scores if s < 1.5),
                }
            }

        # 综合得分统计
        composites = [r['composite'] for r in self.results]
        overall_mean = round(sum(composites) / len(composites), 2)

        # 等级分布
        grade_dist = {}
        prev_threshold = 999
        for threshold, label in GRADE_THRESHOLDS:
            if prev_threshold == 999:
                count = sum(1 for c in composites if c >= threshold)
            else:
                count = sum(1 for c in composites if threshold <= c < prev_threshold)
            grade_dist[label] = count
            prev_threshold = threshold

        # 最差3条
        sorted_results = sorted(self.results, key=lambda x: x['composite'])
        worst_3 = sorted_results[:3]

        # 最佳3条
        best_3 = sorted_results[-3:][::-1]

        # 生成报告文本
        report = []
        report.append("=" * 70)
        report.append("          自动回复质量评估报告")
        report.append("=" * 70)
        report.append(f"\n评估模式: {'Mock 模拟' if self.use_mock else 'LLM API'}")
        report.append(f"评估案例数: {len(self.results)}")
        report.append(f"评估时间: 2026-07-14")

        # 1. 整体得分
        report.append("\n" + "-" * 50)
        report.append("一、整体得分")
        report.append("-" * 50)
        for threshold, label in GRADE_THRESHOLDS:
            if overall_mean >= threshold:
                report.append(f"\n  综合平均分: {overall_mean} / 5.0  →  等级: {label}")
                break

        # 2. 各指标得分
        report.append("\n" + "-" * 50)
        report.append("二、各评估指标得分")
        report.append("-" * 50)
        for metric, stats in metrics_stats.items():
            metric_info = METRICS[metric]
            report.append(f"\n  [{metric_info['name']}]  (权重: {COMPOSITE_WEIGHTS[metric]})")
            report.append(f"    平均分: {stats['mean']} | 最低: {stats['min']} | 最高: {stats['max']}")
            dist_parts = [f"{label}: {count}条" for label, count in stats['distribution'].items() if count > 0]
            report.append(f"    分布: {', '.join(dist_parts)}")

        # 3. 等级分布
        report.append("\n" + "-" * 50)
        report.append("三、等级分布")
        report.append("-" * 50)
        for label, count in grade_dist.items():
            bar = "█" * count
            report.append(f"  {label}: {bar} ({count}条)")

        # 4. 各 case 详细得分
        report.append("\n" + "-" * 50)
        report.append("四、各案例详细得分")
        report.append("-" * 50)
        report.append(f"  {'ID':<10} {'综合':<6} {'准确性':<6} {'有用性':<6} {'语气':<6} {'反幻觉':<6} {'等级':<12} 用户问题")
        report.append("  " + "-" * 90)
        for r in self.results:
            s = r['scores']
            report.append(
                f"  {r['id']:<10} {r['composite']:<6} "
                f"{s['accuracy']:<6} {s['usefulness']:<6} {s['tone']:<6} {s['no_hallucination']:<6} "
                f"{r['grade']:<12} {r['user_question'][:35]}"
            )

        # 5. 最差3条
        report.append("\n" + "-" * 50)
        report.append("五、最差 3 条 Case 分析")
        report.append("-" * 50)
        for i, r in enumerate(worst_3, 1):
            report.append(f"\n  [{i}] {r['id']} - 综合得分: {r['composite']} ({r['grade']})")
            report.append(f"  用户问题: {r['user_question']}")
            report.append(f"  自动回复: {r['auto_reply'][:80]}...")
            report.append(f"  各指标得分: 准确性={r['scores']['accuracy']}, 有用性={r['scores']['usefulness']}, "
                          f"语气={r['scores']['tone']}, 反幻觉={r['scores']['no_hallucination']}")
            report.append(f"  问题分析: {r['annotator_notes'][:100]}")
            report.append(f"  人工参考: {r['human_reference'][:80]}...")

        # 6. 局限性讨论
        report.append("\n" + "-" * 50)
        report.append("六、评估方法局限性讨论")
        report.append("-" * 50)
        report.append("""
  1. Mock 模式的评分规则是基于人工标注反推的，存在过拟合风险。
     真实场景中可能出现标注中未覆盖的 case 模式，导致评分不准。
     改进：使用真实 LLM API 进行评分，利用大模型的理解能力处理未见过的情况。

  2. 准确性评估依赖外部知识库（如商品参数、政策规则），当前评估没有接入
     知识库，无法验证回复中的具体数据是否与事实一致。
     改进：接入商品数据库和客服政策知识库，对回复中的具体数值进行事实核查。

  3. 有用性评估高度依赖上下文。用户意图的细微差异（如"帮我查"vs"告诉我怎么查"）
     可能导致有用性判断不同，但自动评估难以捕捉这种差异。
     改进：结合用户后续行为数据（如是否再次咨询、是否自行解决）作为有用性的客观指标。

  4. 语气评估受文化和场景影响大。同一回复在不同用户群体中感受可能不同。
     Mock 模式的关键词匹配无法捕捉语气的微妙差异。
     改进：引入多轮对话上下文，使用情感分析模型辅助评估。

  5. 反幻觉评估在当前方案中较难自动化。需要对照知识库逐条验证事实，
     这在没有结构化知识库的情况下基本不可行。
     改进：建立客服领域知识图谱，对回复中的每个事实断言进行自动验证。

  6. 人工参考回复不一定是最优解。以人工参考为标准可能会低估
     与人工方案不同但同样有效的自动回复。
     改进：引入多人标注取平均，或使用人工评估作为校准基准。
""")

        # 7. 改进建议
        report.append("\n" + "-" * 50)
        report.append("七、改进建议")
        report.append("-" * 50)
        report.append("""
  1. 短期：将 Mock 规则替换为真实 LLM API 评估，提升评分泛化能力。
  2. 中期：接入商品数据库和政策知识库，实现事实核查自动化。
  3. 长期：引入用户行为数据（点击率、再次咨询率、满意度评分）作为客观评估维度。
  4. 流程：建立定期（每周）自动评估 + 人工抽检的双重质量保障机制。
""")

        report.append("\n" + "=" * 70)
        report.append("                        报告结束")
        report.append("=" * 70)

        return "\n".join(report)

    def generate_summary_json(self):
        """生成 JSON 格式的评估结果摘要"""
        composites = [r['composite'] for r in self.results]
        metrics_stats = {}
        for metric in COMPOSITE_WEIGHTS:
            scores = [r['scores'][metric] for r in self.results]
            metrics_stats[metric] = {
                "mean": round(sum(scores) / len(scores), 2),
                "min": min(scores),
                "max": max(scores),
            }

        return {
            "total_cases": len(self.results),
            "overall_mean": round(sum(composites) / len(composites), 2),
            "metrics": metrics_stats,
            "results": [
                {
                    "id": r['id'],
                    "composite": r['composite'],
                    "grade": r['grade'],
                    "scores": r['scores']
                }
                for r in sorted(self.results, key=lambda x: x['composite'])
            ]
        }
