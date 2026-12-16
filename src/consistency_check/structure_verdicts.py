"""Compare reviewed class constraints using IDs grounded in a single model."""
from .vendor.quantity import compare_intervals, parse_multiplicity, interval_text


CLASS_KINDS = {'class', 'entity', 'interface', 'datatype'}
ASSOCIATION_KINDS = {'association', 'aggregation', 'composition'}


def class_constraint_verdict(obligation, models, supplied, decision, normalizer):
    """Return a verdict and evidence IDs when a class constraint has a witness.

    Semantic IDs can disambiguate names across languages. They never override
    conflicting exact matches or substitute for the parsed owner and endpoints.
    """
    expectation = obligation.get('expectation')
    if not expectation or expectation['rule'] not in ('attribute', 'multiplicity'):
        return None
    witnesses = decision['witness_element_ids']
    if not witnesses:
        return None
    if len(models) != 1:
        return 'Uncertain', '需要在各相关类图中分别确认结构对应关系。', witnesses
    attribute = expectation['rule'] == 'attribute'
    allowed = {'attribute'} if attribute else ASSOCIATION_KINDS
    if any(supplied[ident]['kind'] not in allowed for ident in witnesses):
        return 'Uncertain', '见证元素类型不符合所属类或关联端检查。', witnesses
    inventory = {e['id']: e for e in models[0]['elements']}

    def resolve(role, kinds):
        selector = expectation[role]
        eligible = {ident for ident, element in inventory.items() if element['kind'] in kinds
                    and selector['kind'] in ('', 'business_class', element['kind'])}
        exact = {ident for ident in eligible if normalizer.equal(
            inventory[ident]['name'], selector['name'], inventory[ident]['kind'])}
        proposed = decision.get(role + '_element_ids', [])
        if proposed:
            if (len(proposed) == 1 and proposed[0] in eligible and proposed[0] in supplied
                    and len(exact) <= 1 and (not exact or proposed[0] in exact)):
                return proposed[0]
            return None
        return next(iter(exact)) if len(exact) == 1 else None

    subject = resolve('subject', CLASS_KINDS)
    target = resolve('target', {'attribute'} if attribute else CLASS_KINDS)
    if subject is None or target is None or decision['confidence'] < .7:
        return 'Uncertain', '无法唯一确认需求对象与当前模型元素的对应关系。', witnesses

    if attribute:
        if set(witnesses) != {target}:
            return 'Uncertain', '属性映射和提交的属性见证不一致。', witnesses
        actual = inventory[target]['properties']
        if actual.get('owner') != subject:
            evidence = list(dict.fromkeys([target, subject, actual.get('owner')]))
            return 'Uncertain', '定位到的属性属于其他类，当前见证无法满足需求的属性归属。', [
                ident for ident in evidence if ident in inventory]
        expected_type = expectation['value']
        if expected_type and not normalizer.equal(actual.get('type', ''), expected_type, 'datatype'):
            reason = ('属性归属已验证。检查约束把多个取值放在类型字段，需分别核对取值与类型。'
                      if '|' in expected_type else '属性归属已验证，类型约束仍需核对。')
            return 'Uncertain', reason, [target, subject]
        return 'Consistent', f'{inventory[target]["name"]} 的所属类为 {inventory[subject]["name"]}，符合需求。', [target, subject]

    expected = parse_multiplicity(expectation['value'])
    if expectation['context'] or subject == target or expected['status'] != 'specified':
        return 'Uncertain', '数量的适用条件、关联端方向或期望数量仍需确认。', witnesses
    related = [e for e in inventory.values() if e['kind'] in ASSOCIATION_KINDS
               and {e['properties'].get('source'), e['properties'].get('target')} == {subject, target}]
    if len(related) != 1 or set(witnesses) != {related[0]['id']}:
        return 'Uncertain', '无法唯一定位同时连接指定主体和目标的关联。', witnesses
    ends = [end for end in related[0]['properties'].get('ends', []) if end['class_id'] == target]
    actual = ends[0]['multiplicity'] if len(ends) == 1 else parse_multiplicity(None)
    comparison = compare_intervals(expected, actual)
    evidence = [related[0]['id'], subject, target]
    if comparison['status'] == 'unknown':
        return 'Uncertain', '目标关联端的多重性未明确标注或无效。', evidence
    direction = f'{inventory[subject]["name"]} 对 {inventory[target]["name"]} 的数量'
    if comparison['status'] == 'equal':
        return 'Consistent', f'{direction}为 {interval_text(actual)}，符合需求。', evidence
    return 'Conflict', f'{direction}应为 {interval_text(expected)}，图中为 {interval_text(actual)}。', evidence
