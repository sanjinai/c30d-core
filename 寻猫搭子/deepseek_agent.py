"""Text-only assistant. No camera, sockets to the chassis, or action execution."""
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import threading

MODEL = 'deepseek-flash'
KEY = Path.home()/'.config/songguo/deepseek.key'
SLOTS = threading.BoundedSemaphore(2)
PROMPT = """你是小满，松果物业服务工作台的中文助手，文字模型为 DeepSeek Flash。
回答物业工作和日常问题，短而具体。你只看到本次文字对话，不能看到现场、得知实时状态或声称执行了任何动作。
可指导用户在工作台打开图传、描述画面、拍照、寻找目标、停车。视觉问答通过松果 CAM 与 MAP 另行处理。
只输出 JSON 对象 {"answer":"给用户的回复","motion":null}。仅当用户直接、肯定要求单次小幅移动且未指定数值时，
可将 motion 改为 forward、back、left、right 之一，分别建议前进3厘米、后退3厘米、左转15度、右转15度，必须说明等待人工确认。
提问、否定、引用、条件句、复合动作、指定距离、方向不明均不得提议移动。不得声称已下发、已移动、已停车或已看到目标。"""
MOVES = {'forward':'前进3厘米','back':'后退3厘米','left':'左转15度','right':'右转15度'}


def chat(data):
    text = data.get('text') if isinstance(data,dict) else None
    if not isinstance(text,str) or not 0 < len(text.strip()) <= 2000:
        return {'error':'请发送 1 到 2000 字的文字。'}
    history = data.get('history',[])
    if not isinstance(history,list):
        return {'error':'对话格式有误。'}
    messages = [{'role':'system','content':PROMPT}]
    for h in history[-8:]:
        if isinstance(h,dict) and h.get('role') in ('user','assistant') and isinstance(h.get('content'),str):
            messages.append({'role':h['role'],'content':h['content'][:1200]})
    messages.append({'role':'user','content':text.strip()})
    if any(re.search(r'sk-[A-Za-z0-9_-]{20,}|data:(image|audio)/',m['content']) for m in messages):
        return {'error':'请移除密钥、图片或音频后再发送文字。'}
    if not SLOTS.acquire(blocking=False):
        return {'error':'小满正在回复，请稍后再试。'}
    conn=None
    try:
        key=os.environ.get('DEEPSEEK_API_KEY') or KEY.read_text().strip()
        if not key:
            return {'error':'请在 Mac 上配置 DeepSeek 密钥。'}
        payload={'model':MODEL,'messages':messages,'thinking':{'type':'disabled'},
                 'response_format':{'type':'json_object'},'max_tokens':512,'temperature':0.2}
        conn=HTTPSConnection('api.deepseek.com',timeout=16)
        conn.request('POST','/chat/completions',json.dumps(payload).encode(),
                     {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        res=conn.getresponse()
        if res.status!=200:
            return {'error':{401:'DeepSeek 密钥无效。',402:'DeepSeek 余额不足。',429:'DeepSeek 请求频繁，请稍后再试。'}.get(res.status,'DeepSeek 请求失败（HTTP %d）。'%res.status)}
        raw=json.loads(res.read(131072))
        result=json.loads(raw['choices'][0]['message']['content'])
        answer=result['answer']
        if not isinstance(answer,str) or not answer.strip():
            raise ValueError()
        out={'answer':answer.strip()[:2000],'model':MODEL}
        move=result.get('motion')
        # The model can only suggest one small movement. Browser confirmation is required.
        if isinstance(move,str) and move in MOVES and re.fullmatch(
                r'(?:小满|请|麻烦|帮我|小车|稍微|再|往|朝|向|给我)*(前|后|左|右|靠近|走近|凑近|退|倒车)(?:边|移|挪|动|开|走|偏|转|点|一点|一下|一些|些|儿|吧|。|！)*',text.strip()):
            out['motion']=MOVES[move]
        return out
    except FileNotFoundError:
        return {'error':'Mac 尚未配置 DeepSeek 密钥。'}
    except (OSError,HTTPException,KeyError,IndexError,ValueError,TypeError):
        return {'error':'DeepSeek 未返回有效回复，请稍后重试。本次未执行动作。'}
    finally:
        if conn:conn.close()
        SLOTS.release()
