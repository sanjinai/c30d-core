"""Local search and photo comparison for the 18765 console. No motor or camera access."""
import base64
import threading

guard = threading.Lock()
engine = None


def photo(data):
    if not isinstance(data, str) or not data.startswith('data:image/jpeg;base64,'):
        raise ValueError('请重新选择照片')
    return base64.b64decode(data.split(',', 1)[1], validate=True)


def process(action, data):
    global engine
    with guard:
        if engine is None:
            from patrol_service import Patrol
            from cats import decode
            engine = Patrol(None, decode, photo)
        if action == '/plan':
            prompt = data.get('prompt', '')
            image = data.get('image')
            if image and ('猫' in prompt or not prompt) and not engine.cat:
                from cats import Matcher
                try:
                    engine.cat = Matcher()
                except (OSError, RuntimeError, ValueError):
                    pass
            plan = engine.plan(dict(prompt=prompt, image=image, area=data.get('area')))
            return {**{k: plan[k] for k in ('target','token','engine','length','width','step')},
                    'stops': len(plan['steps'])}
        if action == '/forget':
            engine.jobs.pop(data.get('token'), None)
            return {}
        return engine.inspect(dict(source='local', image=data.get('image'), token=data.get('token'),
                                   current=True))
