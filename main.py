"""
自动回复质量评估流水线 - 主入口
"""

import os
import sys
import json
from evaluator import Evaluator


def main():
    # 数据文件路径
    base_dir = os.path.dirname(os.path.abspath(__file__))
    # 数据文件在桌面上
    desktop_dir = os.path.join(os.path.dirname(base_dir))

    auto_replies_path = os.path.join(desktop_dir, "task3_auto_replies.json")
    human_ref_path = os.path.join(desktop_dir, "task3_human_ref.json")

    # 验证文件存在
    for path, name in [(auto_replies_path, "auto_replies.json"),
                       (human_ref_path, "human_ref.json")]:
        if not os.path.exists(path):
            print(f"错误: 找不到 {name} 文件: {path}")
            print("请确保数据文件在桌面上")
            sys.exit(1)

    print("=" * 60)
    print("   自动回复质量评估流水线 v1.0")
    print("=" * 60)

    # 选择评估模式
    use_mock = True  # 默认使用 Mock 模式
    api_key = os.environ.get("OPENAI_API_KEY")

    if api_key and len(sys.argv) < 2:
        print("\n检测到 OPENAI_API_KEY 环境变量")
        choice = input("是否使用真实 LLM API 评估? (y/n, 默认 n): ").strip().lower()
        use_mock = (choice != 'y')
    elif '--real' in sys.argv and api_key:
        use_mock = False
    elif '--mock' in sys.argv:
        use_mock = True

    print(f"\n评估模式: {'Mock 模拟评分' if use_mock else '真实 LLM API 评分'}")

    # 初始化评估器
    evaluator = Evaluator(use_mock=use_mock, api_key=api_key)

    # 加载数据
    print("\n加载数据...")
    evaluator.load_data(auto_replies_path, human_ref_path)
    print(f"  加载 {len(evaluator.auto_replies)} 条自动回复")
    print(f"  加载 {len(evaluator.human_refs)} 条人工参考")

    # 执行评估
    print("\n开始评估...")
    evaluator.evaluate_all()
    print(f"\n评估完成！共评估 {len(evaluator.results)} 条回复")

    # 生成报告
    report = evaluator.generate_report()

    # 保存报告
    report_path = os.path.join(base_dir, "report.txt")
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(report)
    print(f"\n评估报告已保存到: {report_path}")

    # 保存 JSON 摘要
    summary = evaluator.generate_summary_json()
    summary_path = os.path.join(base_dir, "summary.json")
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"JSON 摘要已保存到: {summary_path}")

    # 打印简要结果
    print("\n" + "=" * 60)
    print("   评估摘要")
    print("=" * 60)
    print(f"  综合平均分: {summary['overall_mean']} / 5.0")
    for metric, stats in summary['metrics'].items():
        from config import METRICS
        print(f"  {METRICS[metric]['name']}: {stats['mean']} (最低 {stats['min']}, 最高 {stats['max']})")

    # 打印最差3条
    sorted_results = sorted(evaluator.results, key=lambda x: x['composite'])
    print("\n  最差 3 条:")
    for r in sorted_results[:3]:
        print(f"    {r['id']}: {r['composite']} - {r['user_question'][:40]}...")

    print("\n" + "=" * 60)
    print("详细报告请查看 report.txt")
    print("=" * 60)


if __name__ == "__main__":
    main()
