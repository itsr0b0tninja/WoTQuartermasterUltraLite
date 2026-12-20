"""Account-independent Fully Configured reference projection.

Uses the same native compatibility, build rules, crew definitions and weighted
peer method as Tank Setup. A bounded search is not a global optimum or live
garage stat capture; every candidate explicitly carries its limitations.
"""
from .configuration import SetupReference,compatible,consumable_sets,role_weights,no_fit_slots
from .configuration_rules import configured_merit,configured_projection,vehicle_filter,relative_merit
from .crew import CrewReference,ideal_crew,layout_from
from .suitability import references,score,signature,is_arty,MIN_COVERAGE

class ConfiguredProvider:
    version=3
    def __init__(self,cache):
        self.cache=cache
        self.generation=None
        self.ref=None
        self.crew=None
        self.contexts={}
        self.crew_cache={}
    def prepare(self):
        gen=self.cache.identity()
        if gen!=self.generation:
            self.ref=SetupReference(self.cache);self.crew=CrewReference(self.cache)
            self.contexts={};self.crew_cache={};self.generation=gen
        return self.ref.catalogue()
    def context(self,tank):
        if tank not in self.contexts:
            v=self.cache.get('vehicle',tank);c=self.cache.get('compatibility',tank) or {}
            native=c.get('stock_context') or {};entries=(self.cache.get('fit_profile',c.get('fit_profile')) or {}).get('entries',[])
            slots=[s for s in native.get('slots') or [] if type(s.get('index')) is int and not s.get('dynamic')]
            layout=layout_from(c.get('crew_evidence'))
            allowed={(x['category'],x['slot'],x['item_id']) for x in entries if x['allowed']}
            self.contexts[tank]=(v,c,native,entries,slots,layout,allowed)
        return self.contexts[tank]
    def candidates(self,vehicles,configs,profile):
        cat=self.prepare();weights={k:v for k,v in role_weights(profile).items() if v};self.crew_cache={}
        peers={i:v for i,v in vehicles.items() if v.get('researchable') and is_arty(v)==(profile['role']=='Artillery Support')}
        base=references(peers,{i:next((c for c in configs.get(i,[]) if c.get('stock')),None) for i in peers})
        output={}
        for tank,v in peers.items():
            options=configs.get(tank,[])
            ranked=[(r['score'],c) for c in options if (r:=score(v,c,base,profile)) and r['coverage']>=MIN_COVERAGE]
            ranked.sort(key=lambda x:-x[0])
            stock=next((c for c in options if c.get('stock')),None)
            # Evaluate reference stock and top two distinct module signatures.
            shortlist=[]
            for c in ([stock] if stock else [])+[c for _,c in ranked[:2]]:
                if not any(signature(x['modules'])==signature(c['modules']) for x in shortlist):shortlist.append(c)
            out=[]
            for c in shortlist:
                result=self.configure(tank,c,profile,weights,cat)
                if result is not None:out.append(result)
            if out:output[tank]=out
        if self.cache.identity()!=self.generation:raise ValueError('Reference changed during configured calculation')
        return output
    def configure(self,tank,candidate,profile,weights,cat):
        v,compat,native,entries,slots,layout,allowed=self.context(tank)
        if not v or not layout:return None
        zero=no_fit_slots(v,compat,native,entries)
        if not entries and not zero:return None
        attrs=candidate['attrs'];mechanics=candidate.get('mechanics',{});clip=mechanics.get('clip') or []
        magazine=len(clip)==2 and type(clip[0]) is int and clip[0]>1 and not mechanics.get('special')
        crew_key=(tuple((x['role'],tuple(x['secondary'])) for x in layout),magazine)
        if crew_key not in self.crew_cache:self.crew_cache[crew_key]=ideal_crew(self.crew,layout,profile,magazine)
        crew,crew_items,crew_unknown=self.crew_cache[crew_key]
        if crew is None:return None
        field=self.ref.field_plan(v,compat,weights,attrs)
        if field['status'] not in ('not_applicable','reference_plan'):return None
        equipment=[{**i,'vehicle_class':v['class'],'stationary':False} for i in cat['items']['equipment'] if
                   candidate['stock'] or vehicle_filter(i.get('filter'),v) is True]
        # Passive roles have documented stationary bonuses under a static
        # reference scenario, not while moving or immediately after stopping.
        stationary=profile['name'] in ('Passive Scout','Concealed Sniper','Defensive Fighter')
        for i in equipment:i['stationary']=stationary
        common=crew_items+field['effects']
        # Cache individual utility by item + bonus category; beam retains a
        # few coherent alternatives, then evaluate actual composed attributes.
        utility={};item_utility={}
        def order(slot,category):
            key=(slot,tuple(category))
            if key not in utility:
                rows=[]
                for i in equipment:
                    if ('equipment',slot,i['id']) not in allowed:continue
                    item={**i,'slot':slot,'slot_categories':list(category)}
                    ik=(i['id'],bool(set(category)&set(i.get('categories',[]))))
                    if ik not in item_utility:item_utility[ik]=configured_merit(attrs,[item],weights,mechanics,layout)
                    u=item_utility[ik]
                    rows.append((u,item))
                rows.sort(key=lambda x:(-x[0],x[1]['id']))
                # Include enough distinct family alternatives for conflict resolution.
                utility[key]=rows[:16]
            return utility[key]
        variants=[slots]
        if field.get('slot'):
            free=next((s for s in slots if not (s.get('slot') or {}).get('categories')),None)
            if free:
                for category in ('firepower','mobility','survivability','stealth'):
                    variants.append([{**s,'slot':{**s['slot'],'categories':[category]}} if s['index']==free['index'] else s for s in slots])
        fits=[]
        for variant in variants:
            beam=[(0.,[])]
            for s in variant:
                opts=order(s['index'],(s.get('slot') or {}).get('categories',[]))
                expanded=[(u+w,items+[i]) for u,items in beam for w,i in opts if all(compatible(i,j) for j in items)]
                expanded.sort(key=lambda x:-x[0]);beam=expanded[:6]
                if not beam:break
            fits.extend(beam[:2])
        if not fits and slots:return None
        if not slots:fits=[(0.,[])]
        cs=consumable_sets(cat['items']['consumables'],entries,weights,attrs)
        if not cs and zero:cs=[(0.,[])]
        if not cs:return None
        # Collapse equivalent consumable permutations; prefer the higher
        # modeled permanent effect (food/fuel) while retaining repair/medical.
        cons=[(configured_merit(attrs,a,weights,mechanics,layout),a) for _,a in cs]
        cons.sort(key=lambda x:-x[0]);cons=cons[:3]
        best=None
        for _,eq in fits:
            for _,supplies in cons:
                items=common+eq+supplies
                projected,unsupported=configured_projection(attrs,items,mechanics,layout)
                u=relative_merit(attrs,projected,weights)
                if best is None or u>best[0]:best=(u,eq,supplies,projected,unsupported)
        if best is None:return None
        _,eq,supplies,projected,unsupported=best
        limitations=['Bounded module/equipment search; reference composition, not live combined statistics',
                     'Reference crew, concealment and firing cycles checked against sampled game configurations; other combinations, cooling parameters and conditional battle effects remain provisional']
        if not candidate['stock']:limitations.append('Upgraded fit uses captured component and stock fit checks plus native vehicle filter')
        if stationary:limitations.append('Stationary equipment assumes its activation condition; moving concealment does not gain a stationary bonus')
        limitations.extend(sorted(set(unsupported+crew_unknown)))
        result={**candidate,'attrs':projected,'quality':'reference_configured_projection','provisional':True}
        result['configuration']={'equipment':[{'id':i['id'],'slot':i['slot'],'categories':i['slot_categories']} for i in eq],
                                 'consumables':[{'id':i['id'],'slot':i['slot']} for i in supplies],
                                 'crew':crew,'field_steps':[{'id':s['id'],'choice':(s.get('choice') or {}).get('name')} for s in field['steps']],
                                 'limitations':limitations}
        return result
