"""Локальный запуск плана без Telegram и языковой модели."""
import argparse
import asyncio
import json
import mimetypes
import shutil
import tempfile
from pathlib import Path

from .jobs import Job
from .project import LIMIT,MODES,require
from .legacy import ApiError

async def main():
    cli=argparse.ArgumentParser(description="Собрать фильм, GIF или картинку по плану")
    cli.add_argument("plan",type=Path,help="План JSON")
    cli.add_argument("files",nargs="*",type=Path,help="Локальные исходники в порядке нумерации")
    cli.add_argument("--mode",choices=MODES)
    cli.add_argument("--preview",action="store_true")
    cli.add_argument("--sheet",action="store_true")
    cli.add_argument("--range",nargs=2,type=float,metavar=("START","END"))
    cli.add_argument("--out",type=Path,default=Path("outputs"))
    args=cli.parse_args()
    try:
        require(args.plan.stat().st_size<=LIMIT,"План слишком большой")
        plan=json.loads(args.plan.read_text(encoding="utf-8-sig"))
        if args.mode:plan['mode']=args.mode
        require(len(args.files)<=10,"До 10 исходников")
        files=[]
        for item in args.files:
            require(item.is_file(),"Нет исходника "+item.name)
            media=(mimetypes.guess_type(item.name)[0] or '').split('/')[0]
            require(media in ('video','image','audio'),"Нужно расширение файла мультимедиа")
            files.append(({'video':'video','image':'photo','audio':'sound'}[media],str(item),None))
        job=Job()
        with tempfile.TemporaryDirectory() as folder:
            meta=await job.run('inspect',files,folder) if files else []
            options={'preview':args.preview}
            if args.range:options.update(start=args.range[0],end=args.range[1])
            if args.sheet:
                from .project import normalize
                length=normalize(plan,meta)['duration']
                options['times']=[length*(i+.5)/6 for i in range(6)]
            info=await job.run('render',files,folder,plan=plan,meta=meta,options=options)
            src=Path(info['path'])
            args.out.mkdir(parents=True,exist_ok=True)
            dest=args.out/(args.plan.stem+('-preview' if args.preview else '')+src.suffix)
            require(dest.resolve() not in [p.resolve() for p in args.files],"Выбери другой каталог вывода")
            shutil.copyfile(src,dest)
            info['path']=str(dest)
            print(json.dumps(info,ensure_ascii=False,indent=2))
    except (ApiError,ValueError,KeyError,OSError) as exc:cli.error(str(exc))

if __name__=='__main__':
    asyncio.run(main())
